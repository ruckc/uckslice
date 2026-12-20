"""Who is calling: user records and attribution helpers (portable SQL via the DB wrapper only)."""
from fastapi import Request


def upsert_user(db, provider: str, sub: str, email, name, picture) -> None:
    db.execute("INSERT INTO users(provider, sub, email, name, picture) VALUES(?,?,?,?,?) "
               "ON CONFLICT (provider, sub) DO UPDATE SET email=EXCLUDED.email, name=EXCLUDED.name, "
               "picture=EXCLUDED.picture, last_login=now()", (provider, sub, email, name, picture))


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
    db.execute("INSERT INTO push_sub_users(endpoint, provider, sub, email) VALUES(?,?,?,?) "
               "ON CONFLICT (endpoint) DO UPDATE SET provider=EXCLUDED.provider, sub=EXCLUDED.sub, email=EXCLUDED.email",
               (endpoint, user["provider"], user["sub"], user.get("email")))


def record_operator_requester(db, request_id: int, principal: str | None, email: str | None) -> None:
    if not principal:
        return
    db.execute("INSERT INTO operator_request_users(request_id, principal, email) VALUES(?,?,?) "
               "ON CONFLICT (request_id) DO UPDATE SET principal=EXCLUDED.principal, email=EXCLUDED.email",
               (request_id, principal, email))
