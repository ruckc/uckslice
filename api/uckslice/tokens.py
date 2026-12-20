"""Bearer API tokens. Only SHA-256 hashes are stored; the secret is shown once at creation."""
import hashlib
import hmac
import os
import secrets

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_tokens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  prefix TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  last_used_at TEXT,
  revoked_at TEXT);
"""


def hash_token(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def ensure_schema(db) -> None:
    with db.lock:
        db.conn.executescript(SCHEMA)


def create_token(db, name: str) -> dict:
    ensure_schema(db)
    secret = "uck_" + secrets.token_urlsafe(32)
    cur = db.execute("INSERT INTO api_tokens(name, token_hash, prefix) VALUES(?,?,?)",
                     (name, hash_token(secret), secret[:8]))
    return {"id": cur.lastrowid, "name": name, "prefix": secret[:8], "token": secret}


def verify_token(db, secret: str) -> bool:
    ensure_schema(db)
    h = hash_token(secret)
    row = db.one("SELECT id, token_hash FROM api_tokens WHERE token_hash=? AND revoked_at IS NULL", (h,))
    if not row or not hmac.compare_digest(row["token_hash"], h):
        return False
    db.execute("UPDATE api_tokens SET last_used_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
    return True


class TokenCreate(BaseModel):
    name: str


router = APIRouter(prefix="/api/tokens", tags=["tokens"])


def _admin(request: Request, authorization: str | None):
    """If UCKSLICE_ADMIN_TOKEN is set, token management requires it as a bearer token.
    Otherwise /api/tokens is as open as the rest of /api (protect it at the proxy)."""
    want = os.environ.get("UCKSLICE_ADMIN_TOKEN")
    if want:
        got = (authorization or "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(got, want):
            raise HTTPException(401, "admin token required", headers={"WWW-Authenticate": "Bearer"})


@router.post("", status_code=201)
def create(body: TokenCreate, request: Request, authorization: str | None = Header(None)):
    _admin(request, authorization)
    if not body.name.strip():
        raise HTTPException(422, "name required")
    return create_token(request.app.state.db, body.name.strip())  # includes the secret, this once


@router.get("")
def list_tokens(request: Request, authorization: str | None = Header(None)):
    _admin(request, authorization)
    db = request.app.state.db
    ensure_schema(db)
    return db.all("SELECT id, name, prefix, created_at, last_used_at, revoked_at FROM api_tokens ORDER BY id")


@router.delete("/{tid}", status_code=204)
def revoke(tid: int, request: Request, authorization: str | None = Header(None)):
    _admin(request, authorization)
    db = request.app.state.db
    ensure_schema(db)
    if not db.one("SELECT id FROM api_tokens WHERE id=?", (tid,)):
        raise HTTPException(404, "no such token")
    db.execute("UPDATE api_tokens SET revoked_at=COALESCE(revoked_at, CURRENT_TIMESTAMP) WHERE id=?", (tid,))
