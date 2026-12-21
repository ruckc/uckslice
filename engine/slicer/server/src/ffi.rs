use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_int, c_ulong};

#[repr(C)]
struct Request {
    model_path: *const c_char,
    config_paths: *const *const c_char,
    n_config_paths: c_int,
    overrides_path: *const c_char,
    out_gcode_path: *const c_char,
    center_on_bed: c_int,
}

extern "C" {
    fn uck_slice(req: *const Request, err: *mut c_char, err_len: c_ulong, stats: *mut c_char, stats_len: c_ulong) -> c_int;
    fn uck_version() -> *const c_char;
}

pub fn version() -> String {
    unsafe { CStr::from_ptr(uck_version()).to_string_lossy().into_owned() }
}

pub struct Outcome {
    pub code: i32,
    pub error: String,
    pub stats: String,
}

/// Blocking: slices one model. Callers must serialise calls (libslic3r keeps global state).
pub fn slice(model: &str, configs: &[String], overrides: Option<&str>, out: &str, center: bool) -> Outcome {
    let model = CString::new(model).unwrap();
    let cfgs: Vec<CString> = configs.iter().map(|c| CString::new(c.as_str()).unwrap()).collect();
    let ptrs: Vec<*const c_char> = cfgs.iter().map(|c| c.as_ptr()).collect();
    let ov = overrides.map(|o| CString::new(o).unwrap());
    let out = CString::new(out).unwrap();
    let req = Request {
        model_path: model.as_ptr(),
        config_paths: ptrs.as_ptr(),
        n_config_paths: ptrs.len() as c_int,
        overrides_path: ov.as_ref().map_or(std::ptr::null(), |o| o.as_ptr()),
        out_gcode_path: out.as_ptr(),
        center_on_bed: center as c_int,
    };
    let mut err = vec![0u8; 4096];
    let mut stats = vec![0u8; 4096];
    let code = unsafe { uck_slice(&req, err.as_mut_ptr() as *mut c_char, err.len() as c_ulong, stats.as_mut_ptr() as *mut c_char, stats.len() as c_ulong) };
    let s = |b: Vec<u8>| String::from_utf8_lossy(&b[..b.iter().position(|&c| c == 0).unwrap_or(b.len())]).into_owned();
    Outcome { code, error: s(err), stats: s(stats) }
}
