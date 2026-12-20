"""All auth-owned tables, in one place. Portable SQL only (SQLite today, PostgreSQL next): no AUTOINCREMENT,
no PRAGMA, no executescript, no dialect functions; text ids generated in Python, epoch seconds in BIGINT
columns, wall-clock stamps via CURRENT_TIMESTAMP. Each statement is run separately through DB.execute.

Side tables (api_token_meta, push_sub_users, operator_request_users) hang off tables owned by other modules,
so those need no ALTER TABLE."""

STATEMENTS = [
    # Federated users, keyed by (provider, sub).
    """CREATE TABLE IF NOT EXISTS users (
         provider TEXT NOT NULL,
         sub TEXT NOT NULL,
         email TEXT,
         name TEXT,
         picture TEXT,
         created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
         last_login TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
         PRIMARY KEY (provider, sub))""",
    # MCP OAuth authorization server: dynamically registered clients (RFC 7591 JSON blob).
    """CREATE TABLE IF NOT EXISTS oauth_clients (
         client_id TEXT PRIMARY KEY,
         info TEXT NOT NULL,
         created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    # Authorization codes (hashed, single use).
    """CREATE TABLE IF NOT EXISTS oauth_codes (
         code_hash TEXT PRIMARY KEY,
         client_id TEXT NOT NULL,
         subject TEXT NOT NULL,
         email TEXT,
         scopes TEXT NOT NULL,
         redirect_uri TEXT NOT NULL,
         redirect_explicit INTEGER NOT NULL DEFAULT 1,
         code_challenge TEXT NOT NULL,
         resource TEXT,
         expires_at BIGINT NOT NULL,
         used INTEGER NOT NULL DEFAULT 0)""",
    # Access and refresh tokens (hashed). family_id groups a code's descendants for reuse detection/revocation.
    """CREATE TABLE IF NOT EXISTS oauth_tokens (
         token_hash TEXT PRIMARY KEY,
         kind TEXT NOT NULL,
         family_id TEXT NOT NULL,
         client_id TEXT NOT NULL,
         subject TEXT NOT NULL,
         email TEXT,
         scopes TEXT NOT NULL,
         resource TEXT,
         expires_at BIGINT NOT NULL,
         revoked INTEGER NOT NULL DEFAULT 0,
         created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    # Scope subset and owner for static personal access tokens (api_tokens.id).
    """CREATE TABLE IF NOT EXISTS api_token_meta (
         token_id INTEGER PRIMARY KEY,
         scopes TEXT,
         created_by TEXT)""",
    # Who owns a push subscription (push_subs.endpoint).
    """CREATE TABLE IF NOT EXISTS push_sub_users (
         endpoint TEXT PRIMARY KEY,
         provider TEXT,
         sub TEXT,
         email TEXT)""",
    # Who asked for an operator action (operator_requests.id): a user, a static token, or an OAuth client.
    """CREATE TABLE IF NOT EXISTS operator_request_users (
         request_id INTEGER PRIMARY KEY,
         principal TEXT,
         email TEXT)""",
]


def ensure_schema(db) -> None:
    for stmt in STATEMENTS:
        db.execute(stmt)
