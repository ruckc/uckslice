# Deploying uckslice on enzarb (Kubernetes)

Runbook for moving the uckslice services (api, web; the Pi's nginx front is replaced by Exposure path routes) from the Pi's docker compose
(`deploy/pi/compose.yaml`) to an enzarb environment: one namespace on a single amd64 node, Pod Security Admission
`restricted`, gVisor (`runsc`) by default. The Pi keeps running **rprox, uckprint and OctoPrint**; it only loses the `uckslice` profile
services. uckslice talks to the printers only through uckprint ([uckprint.md](uckprint.md)).

Manifests live in `deploy/k8s/` (kustomize). Nothing here has been applied to a cluster yet; it was validated with
`kubectl kustomize` and `kubectl apply --dry-run=client` only.

## What was prepared in the repo

| Piece | Detail |
|---|---|
| `api/Dockerfile` | Runs as UID/GID 10001, `HOME=/tmp`, XDG dirs under `/tmp`. Writes only `/data` and `/tmp`. |
| `web/Dockerfile` | Distroless Node.js LTS runtime (`gcr.io/distroless/nodejs<LTS major>-debian13`, no shell or npm), `USER 10001:10001`, writes nothing. |
| routing | No proxy pod: Exposure `slice` (`deploy/k8s/exposure.yaml`) sends the api paths (`/api`, `/auth`, `/authorize`, `/token`, `/register`, `/revoke`, `/mcp`, `/.well-known/oauth-*`) to `uckslice-api:8000` and the rest to `uckslice-web:3000`. Prefixes may not end in `/`; never route all of `/.well-known` (Let's Encrypt HTTP-01 uses `/.well-known/acme-challenge/`). |
| pods | `runAsNonRoot`, 10001, seccomp `RuntimeDefault`, no privilege escalation, `drop: [ALL]`, read-only root fs with emptyDir `/tmp`, no initContainers, no service-account token. |
| `printers.yaml` | ConfigMap `uckslice-printers`, mounted at `/etc/uckslice/printers.yaml` (`UCKSLICE_PRINTERS_FILE`): bed and nozzles for slicing; ids match uckprint's. |
| uckprint | `UCKSLICE_UCKPRINT_URL=http://192.168.23.78/print/api/v1` (ConfigMap, through rprox on the Pi) and `UCKSLICE_UCKPRINT_TOKEN` (Secret, optional until uckprint is running). |

### Verified locally (docker, no cluster)

* api and web images run with `--user 10001:10001 --cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp`
  and a writable `/data`. `/api/health` is ok.
* An Orca slice of `engine/orca/test-cube-20mm.stl` through the API (job reached `done`) works under those restrictions,
  and also under `--runtime=runsc` (gVisor) with the same restrictions. Orca needs no display for `--slice` (the
  `xvfb` in the image is unused: `ORCA_XVFB=0`), writes no config under `$HOME`, and uses `/tmp` for scratch files.
* `postgres:19-alpine` runs under the same restrictions as uid/gid 70 (it needs a passwd entry for initdb; 10001 has none
  in that image) with `PGDATA` in a subdirectory of the volume and emptyDirs for `/tmp` and `/var/run/postgresql`.
* NOT verified: uploads near 200 MB through the Exposure (an unauthenticated 150 MB POST got the api's 401 before the
  body was read) and long-lived `/mcp` streams through it.

## Choose the database

`overlays/db-external` is the **default**: Postgres is an enzarb **pgop** operator instance. Apply `deploy/k8s/pgop/uckslice-pg.yaml` (Cluster, Role and
Database `uckslice`, PostgreSQL 19; do **not** set `postgresMajorVersion`, see the file), then put the URL from Secret
`uckslice-uckslice-credentials` (key `uri`, with `sslmode=require`) in the Secret key `UCKSLICE_DATABASE_URL`
(`postgresql://uckslice:<pw>@<pgop-host>:5432/uckslice?sslmode=require`). The URL stays configurable per environment, no
manifest change needed. `overlays/db-statefulset` is the alternative: a `postgres:19-alpine` StatefulSet
(`uckslice-db`, 10 Gi PVC) with the password from `UCKSLICE_PG_PASSWORD`; the overlay composes the URL.

## Facts a fresh session needs

| Item | Value |
|---|---|
| Repo / branch | `ruckc/uckslice`, deploy from `main` (not protected). The enzarb GitHub App must be installed on the repo (owner's step; a missing install shows as "blocked" under Settings > CI in enzarb). |
| CI | `.github/workflows/app-images.yml`, `runs-on: enzarb` (amd64 only, fresh pod per job, 2 CPU / 4 GiB / 20 GiB by default; ask an admin to raise it if a build runs out). No login step: `docker push` to `enzarb.io` from an enzarb runner just works. The Orca engine image (`ghcr.io/ruckc/uckslice-orca`, public, built by `orca-engine.yml` on GitHub-hosted runners, amd64+arm64) stays on ghcr. |
| Images | `enzarb.io/uckslice-api:<commit sha>` and `enzarb.io/uckslice-web:<commit sha>` (also `:latest`; deploy by sha or digest, not latest). Names have no org path; the registry attributes them to the repo owner. CI (`app-images.yml`) builds with `--pull`; the api also gets `UPGRADE_EPOCH=<UTC date>` so each day's first build reruns its apt upgrade, and web gets `NODE_MAJOR` = the major of `node:lts`. |
| Pull secret | None to create, but the pod specs must name it: enzarb's admission policy `enzarb-env-registry-pulls` rejects any pod with `enzarb.io` images unless every such container has `imagePullPolicy: Always` and the pod has exactly `imagePullSecrets: [{name: enzarb-registry}]` (the environment's own secret; no other, also not on its ServiceAccount). enzarb does not fill these in before validation. The base manifests set both. |
| Environment | name `uckslice` (namespace `env-uckslice`), gVisor, egress default deny, limits 6 CPU / 8 GiB memory / 30 GiB storage. Budget: api request 0.5 CPU / 2 GiB, limit 2 CPU / 4 GiB / 4 GiB ephemeral (measured: a 120 mm, 245k-triangle, 600-layer model peaked at 0.5 GiB; a 220 mm, 980k-triangle, 1100-layer model at 1.7 GiB and 9 s, 111 MiB of G-code; job files go to the `/data` PVC, `/tmp` stays near empty), web 0.5 CPU / 256 MiB / 256 MiB, PVC `/data` 10 GiB (`enzarb-lvm`), Postgres via pgop (or the 10 GiB StatefulSet overlay). The api uses strategy `Recreate`; web rolling updates need one extra pod. |
| Secrets (names only) | `uckslice-secrets`: `UCKSLICE_SESSION_SECRET` (>= 32 chars), `UCKSLICE_UCKPRINT_TOKEN` (uckprint bearer token, optional until uckprint runs), `UCKSLICE_DATABASE_URL` (or `UCKSLICE_PG_PASSWORD` for the StatefulSet overlay), optional `UCKSLICE_VAPID_PRIVATE_KEY`, `UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS` (required: the verified email allowed through auth.ruck.io; the name is left over from the Google login). Values come from the user, never from git or chat. |
| Config | `UCKSLICE_PUBLIC_URL=https://slice.ruck.io`, `UCKSLICE_OIDC_PROVIDERS=ruckio` with `UCKSLICE_OIDC_RUCKIO_*`, `UCKSLICE_UCKPRINT_URL` (ConfigMap `uckslice-config`). Login client: the `OidcClient` in `deploy/k8s/base/oidcclient.yaml` (redirect `https://slice.ruck.io/auth/ruckio/callback`; see docs/auth.md). |
| Internet egress (443) | `auth.ruck.io` (OIDC discovery, token, JWKS). The Google hosts (`accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`, `openidconnect.googleapis.com`) were for the former Google login and are no longer needed. **MCP CIMD**: the api fetches each MCP client's metadata document (its `client_id` URL) over https, so allow the hosts of the clients you use (Claude and Claude Code: `claude.ai`, allowed; client_ids `https://claude.ai/oauth/mcp-oauth-client-metadata` (redirect `https://claude.ai/api/mcp/auth_callback`) and `https://claude.ai/oauth/claude-code-client-metadata` (loopback redirect, any port); VS Code: `vscode.dev`, not allowed yet; Gemini web: metadata document at `accountlinking.google.com`, redirect back to `oauth-redirect.googleusercontent.com`, per a third-party report, unconfirmed here; check the `oauth authorize` log line on the first sign-in. Gemini CLI uses dynamic registration and is not supported). Web push (optional, browser dependent): `fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.push.apple.com`, `*.notify.windows.com`. |
| LAN | TCP 80 to `192.168.23.78` only (use the IP). uckprint is `http://192.168.23.78/print/api/v1` through rprox on the Pi. The user opens the firewall hole. |

## Runbook (for the uckslice session in the enzarb environment)

The enzarb MCP tools create the environment and, with the owner's approval, attach the calling sandbox to it. They do not
deploy: from that sandbox you deploy with `kubectl`.

1. **Environment.** Ask the tools to create environment `uckslice` (limits and egress above). Wait for owner approval and
   for the sandbox attach, then confirm `kubectl -n env-uckslice get pods` works.
2. **Images.** Check that a push to `main` built both images (`gh run list -R ruckc/uckslice --workflow app-images`) and
   note the commit sha. Pin it in `deploy/k8s/base/kustomization.yaml` (`images:` `newTag: <sha>`).
3. **Test first, before deploying anything.**
   * LAN: run a throwaway pod (restricted PSA) in the namespace and `curl -s -o /dev/null -w '%{http_code}\n'
     http://192.168.23.78/print/api/v1/health` (expect 200; any HTTP answer proves the route). If it fails, stop and tell the user (firewall).
   * Egress: `curl -sI https://accounts.google.com/.well-known/openid-configuration` from a pod (expect 200).
   * Slicer under gVisor, non-root: run the api image as a pod with the manifest's securityContext, then
     `kubectl exec` and slice `engine/orca/test-cube-20mm.stl` through the API or run `/opt/orca/bin/orca-slicer --slice 0`
     directly. Locally this worked with `--user 10001 --cap-drop ALL --read-only --tmpfs /tmp` and under `runsc`. If it
     fails in the cluster, **stop and send the exact error output to the enzarb session**; do not weaken the securityContext.
4. **Secrets and DB.** Create `uckslice-secrets` from `deploy/k8s/secrets.example.yaml` (user supplies values). For the
   default overlay, create a pgop Cluster and put its URL in `UCKSLICE_DATABASE_URL`
   (`postgresql://uckslice:<pw>@<host>:5432/uckslice?sslmode=require`); otherwise use the `db-statefulset` overlay.
5. **Apply.** `kubectl apply -k deploy/k8s/overlays/db-external` (or `db-statefulset`), then
   `kubectl -n env-uckslice rollout status deploy/uckslice-api deploy/uckslice-web`. Pods rejected
   by PSA/gVisor: read the event; nothing in the specs needs privileges.
6. **Data (optional).** The api creates its schema on start. To carry over jobs, export from the Pi's
   `uckslice-data` volume and import into the new database (`kubectl cp` files into `/data`). Do it with the Pi api stopped.
7. **Internal verification** (before publishing): from a throwaway pod (this sandbox cannot exec or port-forward),
   `curl http://uckslice-api:8000/api/health` returns `{"status":"ok"}`; `/api/printers` without login is 401;
   `/.well-known/oauth-authorization-server` shows `client_id_metadata_document_supported: true` and **no**
   `registration_endpoint`; `/.well-known/oauth-protected-resource` answers.
8. **Publish last.** Apply `deploy/k8s/exposure.yaml` (default service `uckslice-web:3000`, api path routes) with
   **no hosts first**. Only after the enzarb session confirms the DNS CNAME for
   `slice.ruck.io` (DNS goes through the enzarb session and coordinator, not you), add `hosts: [slice.ruck.io]`. The manifest is `deploy/k8s/exposure.yaml` (env-uckslice: `s3l3fjvcwb.enzarb.dev`).
9. **Google OAuth.** Add redirect URI `https://slice.ruck.io/auth/google/callback` in the Google console (keep the old one until
   cutover is done). Log in, slice the 20 mm cube, check
   `/api/printers/{id}/status` shows uckprint's state, and connect an MCP client to `https://slice.ruck.io/mcp` (it identifies itself with a
   CIMD URL; no registration).
10. **Retire the Pi copy.** Done in the repo: `deploy/pi/compose.yaml` no longer has the `uckslice` profile services,
    the `uckslice-data`/`uckslice-pg` volumes, the `uckslice` network, the `uckslice-nginx` config or rprox's `/` route.
    On the Pi (owner): back up `~/compose.yaml`, run `docker compose --profile uckslice down`, copy the new file over
    `~/compose.yaml`, recreate rprox (`docker compose --profile ender5 --profile a350 up -d --no-build --force-recreate
    --no-deps reverse-proxy`), then remove the old volumes. **Keep** `reverse-proxy` (rprox), `ender5`, `a350` and uckprint.

## Behaviour to know about

* **Uploads.** The public address allows roughly 60 s per request and a model upload is one multipart request of up to
  200 MB, so the biggest file needs about 27 Mbit/s upstream. Slower clients should keep models smaller.
* **`/mcp` streams.** The public address requires response headers within 120 s and closes a stream silent for 300 s. The
  mcp SDK's streamable HTTP responses use `sse-starlette`, which sends an SSE comment ping every 15 s by default (not
  disabled by the SDK or by us), so open streams stay alive. The Exposure routes `/mcp` straight to the api
  (no buffering proxy of our own in between). Redeploys and node restarts drop open streams, so MCP clients must reconnect.
* **`/api/jobs/{id}/send`** is asynchronous (issue 29): the api uploads to uckprint in a worker thread, so the 60 s
  limit of the public address does not apply to large G-code.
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
--replicas=0` (keep the PVC and DB). Jobs created on the cluster after cutover are not on the Pi.
After step 8, rollback means restoring `deploy/pi/compose.yaml` from git, restoring the `uckslice-data` volume from the
backup taken in step 8, `docker compose --profile uckslice up -d`, and repointing the route.
