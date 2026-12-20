"""Bearer API tokens. Only SHA-256 hashes are stored; the secret is shown once at creation."""
import hashlib
import hmac
import secrets

from fastapi import APIRouter, HTTPException, Request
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


def create_token(db, name: str, scopes: list[str] | None = None, created_by: str | None = None) -> dict:
    """`scopes=None` means all scopes. Returns the secret once."""
    ensure_schema(db)
    secret = "uck_" + secrets.token_urlsafe(32)
    cur = db.execute("INSERT INTO api_tokens(name, token_hash, prefix) VALUES(?,?,?)",
                     (name, hash_token(secret), secret[:8]))
    if scopes is not None or created_by:
        db.execute("INSERT INTO api_token_meta(token_id, scopes, created_by) VALUES(?,?,?)",
                   (cur.lastrowid, " ".join(scopes) if scopes is not None else None, created_by))
    return {"id": cur.lastrowid, "name": name, "prefix": secret[:8], "scopes": scopes, "token": secret}


def lookup_token(db, secret: str) -> dict | None:
    """Valid, unrevoked token -> {id, name, scopes (list or None=all)}; touches last_used_at."""
    h = hash_token(secret)
    row = db.one("SELECT t.id, t.name, t.token_hash, m.scopes FROM api_tokens t "
                 "LEFT JOIN api_token_meta m ON m.token_id = t.id WHERE t.token_hash=? AND t.revoked_at IS NULL", (h,))
    if not row or not hmac.compare_digest(row["token_hash"], h):
        return None
    db.execute("UPDATE api_tokens SET last_used_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
    return {"id": row["id"], "name": row["name"], "scopes": row["scopes"].split() if row["scopes"] is not None else None}


def verify_token(db, secret: str) -> bool:
    return lookup_token(db, secret) is not None


class TokenCreate(BaseModel):
    name: str
    scopes: list[str] | None = None  # subset of uckslice.read/slice/print; omitted = all


router = APIRouter(prefix="/api/tokens", tags=["tokens"])
VALID_SCOPES = {"uckslice.read", "uckslice.slice", "uckslice.print"}


@router.post("", status_code=201)
def create(body: TokenCreate, request: Request):
    """Needs a logged-in user (enforced by the auth middleware)."""
    if not body.name.strip():
        raise HTTPException(422, "name required")
    if body.scopes is not None and (not body.scopes or set(body.scopes) - VALID_SCOPES):
        raise HTTPException(422, f"scopes must be a non-empty subset of {sorted(VALID_SCOPES)}")
    user = getattr(request.state, "user", None)
    who = (user.get("email") or f"{user['provider']}:{user['sub']}") if user else None
    return create_token(request.app.state.db, body.name.strip(), body.scopes, who)  # includes the secret, this once


@router.get("")
def list_tokens(request: Request):
    db = request.app.state.db
    ensure_schema(db)
    rows = db.all("SELECT t.id, t.name, t.prefix, t.created_at, t.last_used_at, t.revoked_at, m.scopes, m.created_by "
                  "FROM api_tokens t LEFT JOIN api_token_meta m ON m.token_id = t.id ORDER BY t.id")
    for r in rows:
        r["scopes"] = r["scopes"].split() if r["scopes"] is not None else None
    return rows


@router.delete("/{tid}", status_code=204)
def revoke(tid: int, request: Request):
    db = request.app.state.db
    ensure_schema(db)
    if not db.one("SELECT id FROM api_tokens WHERE id=?", (tid,)):
        raise HTTPException(404, "no such token")
    db.execute("UPDATE api_tokens SET revoked_at=COALESCE(revoked_at, CURRENT_TIMESTAMP) WHERE id=?", (tid,))
