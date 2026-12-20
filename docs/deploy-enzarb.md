# Deploying uckslice on enzarb (Kubernetes)

Runbook for moving the uckslice services (api, web, nginx front) from the Pi's docker compose
(`deploy/pi/compose.yaml`) to an enzarb environment: one namespace on a single amd64 node, Pod Security Admission
`restricted`, gVisor (`runsc`) by default. The Pi keeps running **rprox and OctoPrint** (ender5, a350); it only loses the
`uckslice` profile services.

Manifests live in `deploy/k8s/` (kustomize). Nothing here has been applied to a cluster yet; it was validated with
`kubectl kustomize` and `kubectl apply --dry-run=client` only.

## What was prepared in the repo

| Piece | Detail |
|---|---|
| `api/Dockerfile` | Runs as UID/GID 10001, `HOME=/tmp`, XDG dirs under `/tmp`. Writes only `/data` and `/tmp`. |
| `web/Dockerfile` | `USER 10001:10001`, writes nothing. |
| front | `nginxinc/nginx-unprivileged` on **8080**, config from ConfigMap (`deploy/k8s/base/nginx-default.conf`). Same routes as the Pi nginx; `client_max_body_size 200m`, 15 min read/send timeouts, buffering off, HTTP/1.1, `X-Forwarded-Proto/Host`. |
| pods | `runAsNonRoot`, 10001, seccomp `RuntimeDefault`, no privilege escalation, `drop: [ALL]`, read-only root fs with emptyDir `/tmp`, no initContainers, no service-account token. |
| `printers.yaml` | ConfigMap `uckslice-printers`, mounted at `/etc/uckslice/printers.yaml` (`UCKSLICE_PRINTERS_FILE`). OctoPrint URLs are `http://192.168.23.78/ender5` and `/a350` (through rprox on the Pi). |

`public_path` (`/ender5`, `/a350`) only resolves on the Pi's own host (rprox serves those paths there). On
`slice.ruck.io` the UI must link to the Pi explicitly, so each printer may carry an optional absolute `public_url`
(exposed by `/api/printers`); the UI nav and printer card prefer it over `public_path`. Without it the old behaviour is
unchanged.

### Verified locally (docker, no cluster)

* api and web images run with `--user 10001:10001 --cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp`
  and a writable `/data`. `/api/health` is ok.
* An Orca slice of `engine/orca/test-cube-20mm.stl` through the API (job reached `done`) works under those restrictions,
  and also under `--runtime=runsc` (gVisor) with the same restrictions. Orca needs no display for `--slice` (the
  `xvfb` in the image is unused: `ORCA_XVFB=0`), writes no config under `$HOME`, and uses `/tmp` for scratch files.
* `postgres:17-alpine` runs under the same restrictions as uid/gid 70 (it needs a passwd entry for initdb; 10001 has none
  in that image) with `PGDATA` in a subdirectory of the volume and emptyDirs for `/tmp` and `/var/run/postgresql`.
* NOT verified: the nginx front (no registry access from the build machine to pull `nginx-unprivileged`, so
  `nginx -t` and the proxy behaviour were not exercised), and the api against Postgres (the database layer is being
  migrated separately). Run `nginx -t` equivalent by simply checking the front pod comes up and `curl` the checks below.

## Choose the database

`overlays/db-external` is the **default**: Postgres is an enzarb **pgop** operator instance. Create the database and role
in pgop (via the enzarb UI), then put its connection URL in the Secret key `UCKSLICE_DATABASE_URL`
(`postgresql://uckslice:<pw>@<pgop-host>:5432/uckslice?sslmode=require`). The URL stays configurable per environment, no
manifest change needed. `overlays/db-statefulset` is the alternative: a `postgres:17-alpine` StatefulSet
(`uckslice-db`, 10 Gi PVC) with the password from `UCKSLICE_PG_PASSWORD`; the overlay composes the URL.

## Runbook (for the uckslice session in the enzarb environment)

1. **Images.** Make sure `ghcr.io/ruckc/uckslice-api` and `uckslice-web` are published with the non-root Dockerfiles
   (amd64). Pin a tag/digest in `deploy/k8s/base/kustomization.yaml` (`images:`) rather than `latest`.
2. **Namespace + secrets.** In the target namespace create `uckslice-secrets` from `deploy/k8s/secrets.example.yaml`
   (never commit the filled copy). Keys: `UCKSLICE_SESSION_SECRET`, `UCKSLICE_OIDC_GOOGLE_CLIENT_ID`,
   `UCKSLICE_OIDC_GOOGLE_CLIENT_SECRET`, `UCKSLICE_SECRET_KEY`, `UCKSLICE_DATABASE_URL` (db-external) or
   `UCKSLICE_PG_PASSWORD` (db-statefulset), optional `UCKSLICE_VAPID_PRIVATE_KEY` and
   `UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS` (set one: an empty allow list admits any Google account, see `docs/auth.md`).
   Reuse the Pi's `UCKSLICE_SECRET_KEY` (or its `/data/secret.key` contents) so stored OctoPrint API keys decrypt.
3. **Apply.** `kubectl apply -n <ns> -k deploy/k8s/overlays/db-external` (or `db-statefulset`). Check
   `kubectl -n <ns> rollout status deploy/uckslice-api deploy/uckslice-web deploy/uckslice-front`. If pods are rejected,
   read the PSA/gVisor event: nothing in the specs needs privileges.
4. **Data.** The api creates its schema on start. To carry over existing jobs and printer keys, follow the database
   migration notes from the Postgres work (export from the Pi's `uckslice-data` volume, import into the new DB), and copy
   any needed files from the Pi volume into the `uckslice-data` PVC (`kubectl cp` into the api pod, `/data`). Do this
   with the Pi's api stopped (step 8) or accept losing writes since the copy.
5. **Expose.** Publish Service `uckslice-front` (ClusterIP, port 8080) as `https://slice.ruck.io` through enzarb's
   ingress/route. TLS terminates there; it must pass `X-Forwarded-Proto: https`. Keep the Pi's DNS/route for
   `slice.ruck.io` until verification passes (see rollback).
6. **Google OAuth.** In the Google Cloud console add redirect URI `https://slice.ruck.io/auth/callback` (keep the
   current one until cutover is done). `UCKSLICE_PUBLIC_URL=https://slice.ruck.io` and `UCKSLICE_OIDC_PROVIDERS=google`
   are in the `uckslice-config` ConfigMap.
7. **Verify.** `curl https://slice.ruck.io/api/health` returns `{"status":"ok"}`; `/.well-known/oauth-authorization-server`
   and `/.well-known/oauth-protected-resource` answer; `/api/printers` without login is 401; log in with Google;
   slice the 20 mm test cube; the OctoPrint nav links open `http://192.168.23.78/ender5/` and `/a350/`; set each printer's
   API key (`PUT /api/printers/{id}`) and confirm `/api/printers/{id}/status` works from the cluster (needs the firewall
   rule cluster -> 192.168.23.78:80); an MCP client can connect to `/mcp` and call a tool.
8. **Retire the Pi copy.** Only after step 7: on the Pi stop and remove the uckslice services
   (`docker compose --profile uckslice down`, or `rm -sf uckslice uckslice-api uckslice-web`), and delete the `uckslice`
   profile services, the `uckslice-data` volume (after a final backup), the `uckslice-nginx` config and the `uckslice`
   route in the rprox config from `deploy/pi/compose.yaml`. **Keep** `reverse-proxy` (rprox), `ender5`, `a350`: the
   cluster reaches OctoPrint through rprox. Remove the old redirect URI from Google when no longer needed.

## Behaviour to know about

* **Uploads.** The public address allows roughly 60 s per request and a model upload is one multipart request of up to
  200 MB, so the biggest file needs about 27 Mbit/s upstream. Slower clients should keep models smaller.
* **`/mcp` streams.** The public address requires response headers within 120 s and closes a stream silent for 300 s. The
  mcp SDK's streamable HTTP responses use `sse-starlette`, which sends an SSE comment ping every 15 s by default (not
  disabled by the SDK or by us), so open streams stay alive. The nginx front has `proxy_buffering off`,
  `proxy_cache off`, HTTP/1.1, an empty `Connection` header (unless the client upgrades) and a 15 min read timeout,
  well above the 15 s ping. Redeploys and node restarts drop open streams, so MCP clients must reconnect.
* **`/api/jobs/{id}/send`** is becoming asynchronous (issue 29, separate change), which also removes the 60 s limit as a
  concern for pushing large G-code to OctoPrint.
* **Single replica.** The api uses one RWO `/data` volume (strategy `Recreate`) and runs slices in-process. Limits are
  2 CPU / 4 Gi.
* **gVisor risks if something misbehaves** (none seen in local runsc tests with Orca, API and Postgres): software GL
  (`LIBGL_ALWAYS_SOFTWARE=1`) and xvfb are not used for `--slice`; Orca is a large static binary with heavy mmap and many
  threads, so watch memory accounting against the 4 Gi limit; gVisor file I/O on emptyDir/PVC is slower than native,
  which matters for `/tmp` scratch and Postgres fsync latency.

## Rollback

The Pi stays untouched until step 8. To roll back before step 8: point `slice.ruck.io` back at rprox on the Pi
(undo the enzarb route/DNS change) and, if the Google redirect URI was replaced, restore the old one; the Pi's volumes were
never modified. Scale the cluster side down with `kubectl -n <ns> scale deploy/uckslice-api deploy/uckslice-web
deploy/uckslice-front --replicas=0` (keep the PVC and DB). Jobs created on the cluster after cutover are not on the Pi.
After step 8, rollback means restoring `deploy/pi/compose.yaml` from git, restoring the `uckslice-data` volume from the
backup taken in step 8, `docker compose --profile uckslice up -d`, and repointing the route.
