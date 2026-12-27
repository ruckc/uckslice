# Authentication (#24, #26)

Authentication is **always required**. There is no open mode and no bypass flag. The api refuses to start (with an
error naming what is missing) unless all of this is configured:

| Variable | Meaning |
|---|---|
| `UCKSLICE_PUBLIC_URL` | External base URL, e.g. `https://slicer.example.com`. Source of every redirect URI and of the MCP resource identifier `<PUBLIC_URL>/mcp`. Cookies are `Secure` when it is `https`. |
| `UCKSLICE_SESSION_SECRET` | 32+ random characters; signs the session cookie and consent forms. `openssl rand -base64 48` |
| `UCKSLICE_OIDC_PROVIDERS` | Comma list of provider ids, e.g. `google` or `google,authentik`. |
| `UCKSLICE_OIDC_<ID>_CLIENT_ID` / `_CLIENT_SECRET` | OAuth client of that provider (`<ID>` = upper-cased id, `-` becomes `_`). Secret optional for public/PKCE clients except Google. |
| `UCKSLICE_OIDC_<ID>_ISSUER` | Discovery base (`<issuer>/.well-known/openid-configuration`). Defaults to `https://accounts.google.com` for `google`; required otherwise. |
| `UCKSLICE_OIDC_<ID>_SCOPES` | Default `openid email profile`. |
| `UCKSLICE_OIDC_<ID>_LABEL` | Name on the login picker. |
| `UCKSLICE_OIDC_<ID>_ALLOWED_EMAILS` | Comma list; exact addresses or `*@example.com`. Matches only when the IdP says `email_verified` is true. |
| `UCKSLICE_OIDC_<ID>_ALLOWED_DOMAINS` | Comma list matched against the `hd` (Google Workspace hosted domain) claim. |
| `UCKSLICE_OIDC_<ID>_ALLOWED_GROUPS` / `_GROUPS_CLAIM` | Group names and the claim carrying them (default `groups`). Google has no groups claim: use emails/domains. |
| `UCKSLICE_MCP_TRUST_UPSTREAM` | `1` also accepts JWT access tokens minted by a configured IdP for `<PUBLIC_URL>/mcp` (or `UCKSLICE_MCP_AUDIENCE`). Off by default. |
| `UCKSLICE_SESSION_TTL` | Session lifetime in seconds (default 28800). |

Allow rules per provider are OR-ed; if a provider has any rule, a user matching none is denied (403). A provider with
**no** rule admits every account that can authenticate there (for Google: anyone with a Google account); the api
logs a warning at startup. Always set a rule.

Users are stored in `users` keyed by `(provider, sub)` with email, name, picture and `last_login`.

## auth.ruck.io (the ruck.io identity provider)

The only login in the deployment (`UCKSLICE_OIDC_PROVIDERS=ruckio`; Google sign-in was removed on 2026-12-27, the code still supports it).
The client is declared, not created by hand: `deploy/k8s/base/oidcclient.yaml` is an `OidcClient` (auth-operator,
ruckc/auth) with `accessPolicy: admins_only`, redirect `https://slice.ruck.io/auth/ruckio/callback`, and its client
ID derived as `rio_` + base32(SHA-256("env-uckslice/uckslice"))[:26] (`UCKSLICE_OIDC_RUCKIO_CLIENT_ID`). There is no
client secret: the api pod runs as its own ServiceAccount `uckslice-api` (no automatic token) and mounts one projected
token, audience `https://auth.ruck.io`, 1 h, at `/var/run/secrets/auth.ruck.io/token`
(`UCKSLICE_OIDC_RUCKIO_CLIENT_ASSERTION_FILE`). It goes to the token endpoint as `client_assertion` with type
`urn:ietf:params:oauth:client-assertion-type:jwt-bearer`, re-read on every login because the kubelet rotates it.
Callbacks check the RFC 9207 `iss` parameter (required when the IdP advertises it) besides state, PKCE and nonce.
uckslice also enforces its own allow rule after login: the verified email (`UCKSLICE_OIDC_RUCKIO_ALLOWED_EMAILS`,
from the Secret key `UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS`, named after the former Google login; Google's) or `UCKSLICE_OIDC_<ID>_ALLOWED_SUBS` (opaque subject ids).

## Google (first provider)

1. Google Cloud Console, APIs & Services, Credentials, Create OAuth client ID, type **Web application**.
2. Authorized redirect URI: `<PUBLIC_URL>/auth/<provider id>/callback` (Google: `/auth/google/callback`). **It must be `https` on a public domain name**: Google only
   allows `http` for `localhost`, and does not accept bare IP addresses or private TLDs.
3. Configure the consent screen (Internal for a Workspace, or External with test users).

```
UCKSLICE_PUBLIC_URL=https://slicer.example.com
UCKSLICE_SESSION_SECRET=...
UCKSLICE_OIDC_PROVIDERS=google
UCKSLICE_OIDC_GOOGLE_CLIENT_ID=123.apps.googleusercontent.com
UCKSLICE_OIDC_GOOGLE_CLIENT_SECRET=...
UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS=you@example.com,friend@example.com   # and/or ..._ALLOWED_DOMAINS=example.com
```

## Authentik / Keycloak (additional providers)

Authentik: create an OAuth2/OpenID provider (confidential or public with PKCE), redirect URI
`<PUBLIC_URL>/auth/<provider id>/callback` (Google: `/auth/google/callback`), scopes `openid email profile`. Issuer is the provider's "OpenID Configuration Issuer",
e.g. `https://auth.example.com/application/o/uckslice/` (keep the trailing slash). Groups are in the `groups` claim.

```
UCKSLICE_OIDC_PROVIDERS=google,authentik
UCKSLICE_OIDC_AUTHENTIK_ISSUER=https://auth.example.com/application/o/uckslice/
UCKSLICE_OIDC_AUTHENTIK_CLIENT_ID=...   UCKSLICE_OIDC_AUTHENTIK_CLIENT_SECRET=...
UCKSLICE_OIDC_AUTHENTIK_ALLOWED_GROUPS=printer-users
```

Keycloak: client with Standard flow, valid redirect URI `<PUBLIC_URL>/auth/<provider id>/callback` (Google: `/auth/google/callback`), PKCE method S256. Issuer
`https://kc.example.com/realms/<realm>`. Add a "Group Membership" mapper (claim `groups`, full path off) to expose groups.

## Web login (backend-for-frontend)

`GET /auth/login[?provider=id&next=/path]` (a picker page when several providers and no `provider`) starts
authorization code + PKCE (S256) with fresh `state` and `nonce`, kept in a signed 10-minute `HttpOnly` cookie scoped to
`/auth`. `GET /auth/<provider>/callback` checks state, exchanges the code, verifies the ID token (JWKS signature, `iss`, `aud`,
`exp`, `nonce`, `azp`), applies the allow rules, upserts the user and sets the session cookie (`HttpOnly`,
`SameSite=Lax`, `Secure` on https). `POST /auth/logout` clears it, `GET /auth/me` returns the user (401 when logged
out), `GET /auth/providers` lists providers. The browser never sees an IdP token. JWT handling uses PyJWT: it is
already a transitive dependency (the mcp SDK needs it), and discovery plus JWKS verification is all that is needed, so
an OAuth framework (authlib) would only add surface.

Deny-by-default gate: everything is 401 unless it is `/auth/*`, `/api/health`, `/.well-known/*`, the OAuth endpoints
(`/authorize /token /register /revoke`) or `/mcp` (own challenge). That includes `/docs` and `/openapi.json`. The web
shell, manifest and service worker are static files served by the `uckslice-web` container; they contain no data, and
the SPA redirects to `/auth/login?next=...` as soon as `/auth/me` or any `/api` call returns 401.

CSRF: every `POST/PUT/PATCH/DELETE` under `/api` and `/auth/logout` needs an `X-Requested-With` header (a custom header
cannot be sent cross-site without a CORS preflight, which is never granted) and, when `Origin` is present, it must equal
the origin of `UCKSLICE_PUBLIC_URL`. The web app adds the header in `web/src/lib/auth.ts` (a `fetch` wrapper installed in
`hooks.client.ts`). Scripts must send it too. The service worker never caches or intercepts `/api`, `/auth`, `/mcp` or
the OAuth endpoints.

Push subscriptions (`push_sub_users`) and operator requests (`operator_request_users`) record the user or MCP
principal.

## MCP: uckslice is the OAuth 2.1 authorization server

Google (and many IdPs) cannot be an MCP resource-server IdP: opaque access tokens, no dynamic client registration,
audience is the client id. So users sign in upstream through the web session, and uckslice issues its own tokens.

| Endpoint | |
|---|---|
| `/.well-known/oauth-protected-resource` and `/.well-known/oauth-protected-resource/mcp` | RFC 9728; `authorization_servers` is uckslice itself |
| `/.well-known/oauth-authorization-server` | RFC 8414 metadata |
| client identity | **CIMD** (OAuth Client ID Metadata Documents): `client_id` is an https URL serving JSON (`client_id` equal to that URL, `client_name`, `redirect_uris`, `token_endpoint_auth_method: none`). uckslice fetches it (5 s, 32 KiB, no redirects, public IPs only, cached 1 h). Redirect URIs must be `https`, loopback `http`, or a private-use scheme (`cursor://`); a loopback redirect matches on any port (RFC 8252 7.3: Claude Code lists `http://localhost/callback` and listens on a free port). There is **no** `/register` and no other kind of client; the metadata advertises `client_id_metadata_document_supported` and only `none` client authentication (public clients with PKCE). |
| `GET /authorize` | authorization code, **PKCE S256 only**, `resource` must be `<PUBLIC_URL>/mcp`. Sends the browser to `/auth/consent` |
| `/auth/consent` | requires the upstream login, shows the client name, redirect host and the scopes; Approve/Deny (CSRF-protected) |
| `POST /token` | `authorization_code` and `refresh_token`. Refresh tokens rotate; presenting an already-used refresh token or code revokes the whole token family |
| `POST /revoke` | RFC 7009 |

Tokens are opaque (`uckat_...` access, 1 h; `uckrt_...` refresh, 30 days), stored only as SHA-256 hashes, audience
`<PUBLIC_URL>/mcp`. `/mcp` answers 401 with `WWW-Authenticate: Bearer resource_metadata="<PUBLIC_URL>/.well-known/oauth-protected-resource/mcp"`.
Implemented with the mcp SDK's `OAuthAuthorizationServerProvider` (`api/uckslice/auth/oauth.py`).

Scopes, enforced per tool (error text starts with `insufficient_scope`):

| Scope | Tools |
|---|---|
| `uckslice.read` | `list_printers`, `list_profiles`, `get_job`, `list_jobs`, `get_gcode_preview`, `get_printer_status`, `list_models`, `get_model`, `list_benchmarks`, `calibration_results`, `list_laser_presets` |
| `uckslice.slice` | `upload_model`, `submit_slice_job`, `send_job_to_printer`, `organize_model`, `record_print_result`, `run_benchmark`, `create_laser_job` |
| `uckslice.print` | `start_print`, `request_operator_action` |

Scopes do not imply each other. A removed user keeps working until their access token expires (1 h) and their refresh
token is revoked (revoke the client with `/revoke`, or delete the rows in `oauth_tokens`); allow rules are evaluated at
login.

There are no static tokens: MCP clients sign in with OAuth. The **MCP** page (avatar menu) lists the apps the logged-in
user connected (`GET /api/mcp/clients`: client, scopes, connected and last token times) and disconnects one
(`DELETE /api/mcp/clients/{id}` revokes every token of that grant). `GET /api/mcp/server` gives the URL to add.

`UCKSLICE_MCP_TRUST_UPSTREAM=1` additionally accepts upstream-IdP JWTs (signature via JWKS, `iss`, `exp`, `aud` equal to
`<PUBLIC_URL>/mcp` or `UCKSLICE_MCP_AUDIENCE`, provider allow rules, scopes from `scope`/`scp`). Only useful with an IdP
that can mint tokens for this audience (Keycloak, Authentik); never with Google.

MCP clients identify themselves with a CIMD URL, so no pre-registration at the upstream IdP is needed: the clients talk
only to uckslice. The api must be able to reach each client's metadata host over https (add it to the egress allow-list).
Clients that only support dynamic client registration are not supported.

## Reverse proxy

There is no proxy of our own: the enzarb Exposure (`deploy/k8s/exposure.yaml`) routes `/api`, `/auth`, `/authorize`,
`/token`, `/register`, `/revoke`, `/mcp`, `/.well-known/oauth-authorization-server` and
`/.well-known/oauth-protected-resource` to the api and everything else to the web UI. TLS terminates at the enzarb Exposure (Google requires an https
redirect URI). The api builds redirect URIs from `UCKSLICE_PUBLIC_URL`, never from request headers, and runs uvicorn with
`--proxy-headers`. Set `UCKSLICE_PUBLIC_URL` and the providers in ConfigMap `uckslice-config`, and `UCKSLICE_SESSION_SECRET` and the
provider credentials in Secret `uckslice-secrets` (the api refuses to start when they are missing).

## Storage

Auth tables: `users`, `oauth_codes`, `oauth_tokens`, plus side tables `push_sub_users` and `operator_request_users`
(migrations in `api/uckslice/migrations/`; `0010_oauth_only` dropped the static-token tables and `oauth_clients`). Code reaches the database only through `DB.execute/one/all`.
