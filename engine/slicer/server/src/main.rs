//! Stateless slicing service: every request carries the model and the profile JSON; the response is the G-code.
//! Nothing is stored between requests (a per-request temp dir is deleted when the request ends).
mod ffi;

use axum::{
    body::Body,
    extract::{DefaultBodyLimit, Multipart, State},
    http::{header, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use std::{path::PathBuf, sync::Arc};
use tokio::sync::Semaphore;

#[derive(Clone)]
struct App {
    /// libslic3r is not re-entrant across slices, so one slice runs at a time per process.
    gate: Arc<Semaphore>,
}

fn err(status: StatusCode, msg: impl Into<String>) -> Response {
    (status, Json(serde_json::json!({ "error": msg.into() }))).into_response()
}

async fn health() -> Json<serde_json::Value> {
    Json(serde_json::json!({ "status": "ok", "engine": ffi::version() }))
}

/// Deletes the request's temp dir when dropped (also after the G-code stream is finished or abandoned).
struct TempDir(PathBuf);
impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

// POST /v1/slice  multipart/form-data
//   model     file (name must end in .stl, .3mf or .obj)
//   config    one or more JSON files/fields (applied in order: machine, process, filament)
//   overrides optional JSON object
//   center    optional "true"/"false" (default true): put the model in the middle of the bed
async fn slice(State(app): State<App>, mut mp: Multipart) -> Response {
    let dir = std::env::temp_dir().join(format!("uck-{}", uuid::Uuid::new_v4()));
    if let Err(e) = std::fs::create_dir_all(&dir) {
        return err(StatusCode::INTERNAL_SERVER_ERROR, format!("temp dir: {e}"));
    }
    let guard = TempDir(dir.clone());
    let mut model: Option<String> = None;
    let mut configs: Vec<String> = vec![];
    let mut overrides: Option<String> = None;
    let mut center = true;

    while let Ok(Some(field)) = mp.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        let fname = field.file_name().map(|s| s.to_string());
        let Ok(bytes) = field.bytes().await else {
            return err(StatusCode::BAD_REQUEST, format!("could not read field {name}"));
        };
        match name.as_str() {
            "model" => {
                let ext = fname
                    .as_deref()
                    .and_then(|f| f.rsplit('.').next())
                    .map(|e| e.to_ascii_lowercase())
                    .unwrap_or_default();
                if !["stl", "3mf", "obj"].contains(&ext.as_str()) {
                    return err(StatusCode::UNPROCESSABLE_ENTITY, "model file name must end in .stl, .3mf or .obj");
                }
                let p = dir.join(format!("model.{ext}"));
                if std::fs::write(&p, &bytes).is_err() {
                    return err(StatusCode::INTERNAL_SERVER_ERROR, "cannot write model");
                }
                model = Some(p.to_string_lossy().into_owned());
            }
            "config" => {
                let p = dir.join(format!("config{}.json", configs.len()));
                if serde_json::from_slice::<serde_json::Value>(&bytes).is_err() {
                    return err(StatusCode::UNPROCESSABLE_ENTITY, "config is not valid JSON");
                }
                if std::fs::write(&p, &bytes).is_err() {
                    return err(StatusCode::INTERNAL_SERVER_ERROR, "cannot write config");
                }
                configs.push(p.to_string_lossy().into_owned());
            }
            "overrides" => {
                if !serde_json::from_slice::<serde_json::Value>(&bytes).map(|v| v.is_object()).unwrap_or(false) {
                    return err(StatusCode::UNPROCESSABLE_ENTITY, "overrides must be a JSON object");
                }
                let p = dir.join("overrides.json");
                let _ = std::fs::write(&p, &bytes);
                overrides = Some(p.to_string_lossy().into_owned());
            }
            "center" => center = bytes.as_ref() != b"false",
            _ => {}
        }
    }
    let Some(model) = model else {
        return err(StatusCode::UNPROCESSABLE_ENTITY, "missing model");
    };
    if configs.is_empty() {
        return err(StatusCode::UNPROCESSABLE_ENTITY, "at least one config is required");
    }

    let _permit = app.gate.clone().acquire_owned().await.unwrap();
    let out = dir.join("out.gcode").to_string_lossy().into_owned();
    let out2 = out.clone();
    let outcome = tokio::task::spawn_blocking(move || ffi::slice(&model, &configs, overrides.as_deref(), &out2, center)).await;
    let outcome = match outcome {
        Ok(o) => o,
        Err(e) => return err(StatusCode::INTERNAL_SERVER_ERROR, format!("slicer task failed: {e}")),
    };
    if outcome.code != 0 {
        let status = if outcome.code == 1 { StatusCode::INTERNAL_SERVER_ERROR } else { StatusCode::UNPROCESSABLE_ENTITY };
        return err(status, outcome.error);
    }
    // The G-code is read fully, then the temp dir and the slice permit are released before the response is sent.
    let body = match tokio::fs::read(&out).await {
        Ok(b) => b,
        Err(e) => return err(StatusCode::INTERNAL_SERVER_ERROR, format!("no output: {e}")),
    };
    drop(guard);
    drop(_permit);
    Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "text/x.gcode")
        .header("x-uck-stats", outcome.stats.replace(['\n', '\r'], " "))
        .body(Body::from(body))
        .unwrap()
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt().init();
    let addr = std::env::var("UCK_LISTEN").unwrap_or_else(|_| "0.0.0.0:8080".into());
    let app = App { gate: Arc::new(Semaphore::new(1)) };
    let router = Router::new()
        .route("/healthz", get(health))
        .route("/v1/slice", post(slice))
        .layer(DefaultBodyLimit::max(256 * 1024 * 1024))
        .with_state(app);
    let listener = tokio::net::TcpListener::bind(&addr).await.expect("bind");
    tracing::info!("uckslicer-server listening on {addr}, {}", ffi::version());
    axum::serve(listener, router).await.unwrap();
}
