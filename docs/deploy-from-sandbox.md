# Deploy uckslice from an enzarb sandbox

Task for a Claude session in the existing `ruck.io` sandbox, with this repository added to it. It wins over `docs/deploy-enzarb.md` where they differ
(that file has the background and the manifest details).

The environment is `uckslice` (namespace `env-uckslice`, 6 CPU / 8 GiB / 30 GiB). If it does not exist, create it from this
sandbox with `environment_create` and `attach_this_sandbox`; do not touch the sandbox's other environments. Rules: never print, log or commit secret values; never start a print; do not touch the Pi (192.168.23.78) except
through the network connection below; if a test fails, stop and report the exact error; do not weaken any
securityContext; do not change application code (report problems as GitHub issues on `ruckc/uckslice` if `gh` works).

Images (pin in the kustomize `images:`, never `latest`):
`enzarb.io/uckslice-api` and `enzarb.io/uckslice-web`, both at the same commit sha from the
`app-images` workflow. The base manifests already carry the `imagePullPolicy: Always` and
`imagePullSecrets: [{name: enzarb-registry}]` that enzarb's admission policy requires.

## Steps

1. **Network.** Make ONE `environment_egress_set` request that (a) defines a new private destination `printer` =
   `192.168.23.78/32`, TCP 80, and (b) allows `printer` plus these hosts on 443: `accounts.google.com`,
   `oauth2.googleapis.com`, `www.googleapis.com`, `openidconnect.googleapis.com`, `claude.ai`,
   `accountlinking.google.com`. No wildcards. Wait for the owner's approval.
2. **Tests before deploying anything**, with throwaway pods in `env-uckslice`:
   - `curl -s -o /dev/null -w '%{http_code}' http://192.168.23.78/ender5/` expects 200 or 302.
   - `curl -sI https://accounts.google.com/.well-known/openid-configuration` expects 200.
   - Run the api image under the deployment's securityContext (uid 10001, drop ALL, read-only root fs, gVisor) and slice
     `engine/orca/test-cube-20mm.stl`: compose profiles with
     `python3 profiles/compose.py --printer ender5 --nozzle 0.4 --filament pla --brick --out /tmp/p`, then run
     `/opt/orca/bin/orca-slicer --slice 0 --load-settings "/tmp/p/ender5_0.4_pla_brick.machine.json;/tmp/p/ender5_0.4_pla_brick.process.json" --load-filaments /tmp/p/ender5_0.4_pla_brick.filament.json --outputdir /tmp/out /path/test-cube-20mm.stl`.
   - Report the results before continuing.
3. **Database.** `kubectl apply -f deploy/k8s/pgop/uckslice-pg.yaml` (PostgreSQL 19; never set `postgresMajorVersion`)
   and wait for the Cluster, Role and Database to be ready. Read the URL from Secret `uckslice-uckslice-credentials`
   (key `uri`) inside the sandbox and change its `sslmode` to `require`.
4. **Secret `uckslice-secrets`** in `env-uckslice`, built by you, never echoed: `UCKSLICE_SESSION_SECRET` (random, 64 hex
   chars), `UCKSLICE_DATABASE_URL` (step 3), and
   `UCKSLICE_OIDC_GOOGLE_CLIENT_ID` and `UCKSLICE_OIDC_GOOGLE_CLIENT_SECRET` from `~/test.txt` in this sandbox, and
   `UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS` from the task prompt (never empty: that admits any Google account). Use mode-600
   temporary files or environment variables and delete those afterwards; leave `~/test.txt` to the owner. `UCKSLICE_UCKPRINT_TOKEN` is added later, when uckprint runs on the Pi: it arrives out of band and goes from
   a mode-600 file straight into the Secret (`kubectl create secret ... --dry-run=client -o yaml | kubectl apply -f -`
   or `kubectl patch`), never through output.
5. **Config.** ConfigMap `uckslice-config`: `UCKSLICE_PUBLIC_URL=https://slice.ruck.io`,
   `UCKSLICE_OIDC_PROVIDERS=google`, `UCKSLICE_UCKPRINT_URL=http://192.168.23.78/print/api/v1`. The Google callback is `https://slice.ruck.io/auth/google/callback`.
6. **Apply.** `kubectl apply -k deploy/k8s/overlays/db-external` with the images pinned; wait for rollouts of
   `uckslice-api` and `uckslice-web`.
7. **Internal checks** from a throwaway curl pod against `http://uckslice-api:8000` (and `http://uckslice-web:3000/`): `GET /api/health` returns
   `{"status":"ok"}`; `GET /api/printers` without login is 401; `/.well-known/oauth-authorization-server` has
   `client_id_metadata_document_supported: true` and no `registration_endpoint`;
   `/.well-known/oauth-protected-resource` answers.
8. **Publish last.** Apply `deploy/k8s/exposure.yaml` (default `uckslice-web:3000`, api path routes, public) with NO
   hosts. Report the `<name>.enzarb.dev` address. The `slice.ruck.io` host
   is added later through enzarb; do not add it yourself.
9. **Report** what passed, what failed with exact error text, the address, and what the owner must do: add redirect URI
   `https://slice.ruck.io/auth/google/callback` in the Google console. Untested: real Google login, MCP clients, any print.
