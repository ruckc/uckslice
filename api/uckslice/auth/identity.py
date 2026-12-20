"""Who is calling: user records and attribution helpers (portable SQL via the DB wrapper only)."""
from fastapi import Request


def upsert_user(db, provider: str, sub: str, email, name, picture) -> None:
    if db.one("SELECT sub FROM users WHERE provider=? AND sub=?", (provider, sub)):
        db.execute("UPDATE users SET email=?, name=?, picture=?, last_login=CURRENT_TIMESTAMP "
                   "WHERE provider=? AND sub=?", (email, name, picture, provider, sub))
    else:
        db.execute("INSERT INTO users(provider, sub, email, name, picture) VALUES(?,?,?,?,?)",
                   (provider, sub, email, name, picture))


def get_user(db, provider: str, sub: str) -> dict | None:
    return db.one("SELECT * FROM users WHERE provider=? AND sub=?", (provider, sub))


def request_user(request: Request) -> dict | None:
    """The logged-in web user (set by the auth middleware), or None (auth disabled / unauthenticated)."""
    return getattr(request.state, "user", None)


def user_label(user: dict | None) -> str | None:
    return (user.get("email") or f"{user['provider']}:{user['sub']}") if user else None


def record_push_owner(db, endpoint: str, user: dict | None) -> None:
    if not user:
        return
    db.execute("DELETE FROM push_sub_users WHERE endpoint=?", (endpoint,))
    db.execute("INSERT INTO push_sub_users(endpoint, provider, sub, email) VALUES(?,?,?,?)",
               (endpoint, user["provider"], user["sub"], user.get("email")))


def record_operator_requester(db, request_id: int, principal: str | None, email: str | None) -> None:
    if not principal:
        return
    db.execute("DELETE FROM operator_request_users WHERE request_id=?", (request_id,))
    db.execute("INSERT INTO operator_request_users(request_id, principal, email) VALUES(?,?,?)",
               (request_id, principal, email))
