"""Web Push: VAPID keys, subscription storage, notifier and /api/push endpoints.

VAPID keys are generated on first run into the data dir (0600, never in git). Override with
UCKSLICE_VAPID_PRIVATE_KEY (PEM text, or a base64url raw 32-byte key) and UCKSLICE_VAPID_SUBJECT
(a mailto: or https: contact URI; default mailto:admin@uckslice.invalid).
"""
import base64
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, HTTPException, Request
from py_vapid import Vapid02
from pydantic import BaseModel
from pywebpush import WebPushException, webpush

from .db import DB

log = logging.getLogger("uckslice.push")

# event key -> human label (also the order the UI shows them in)
EVENTS: dict[str, str] = {
    "slice_finished": "Slice finished",
    "slice_failed": "Slice failed",
    "upload_done": "Upload to printer done",
    "print_started": "Print started",
    "print_finished": "Print finished",
    "print_failed": "Print failed or cancelled",
    "print_paused": "Print paused",
    "print_resumed": "Print resumed",
    "needs_reset": "Printer needs reset (clear the bed)",
    "operator_action_requested": "Operator action requested (load filament, etc.)",
}

# Off unless the user opts in; end-of-print and slice results are on by default.
OPTIONAL_EVENTS = {"upload_done", "print_started", "print_paused", "print_resumed"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS push_subs (
  endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
  prefs TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def default_prefs() -> dict[str, bool]:
    return {k: k not in OPTIONAL_EVENTS for k in EVENTS}


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class VapidKeys:
    """Loads the VAPID key from env, else the data dir file (generated 0600 on first run)."""

    def __init__(self, key_file: Path, env_key: str | None = None, subject: str | None = None):
        self.subject = subject or "mailto:admin@uckslice.invalid"
        if env_key:
            self.vapid = self._from_text(env_key.strip())
        elif key_file.exists():
            self.vapid = Vapid02.from_pem(key_file.read_bytes())
        else:
            self.vapid = Vapid02()
            self.vapid.generate_keys()
            key_file.parent.mkdir(parents=True, exist_ok=True)
            pem = self.vapid.private_pem()
            fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem)

    @staticmethod
    def _from_text(text: str) -> Vapid02:
        if "BEGIN" in text:
            return Vapid02.from_pem(text.encode())
        return Vapid02.from_string(text)

    @property
    def public_key(self) -> str:
        """Application server key as the browser wants it: base64url uncompressed EC point."""
        raw = self.vapid.public_key.public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint)
        return _b64u(raw)


class PushService:
    def __init__(self, db: DB, keys: VapidKeys, sync: bool = False):
        self.db, self.keys, self.sync = db, keys, sync
        with db.lock:
            db.conn.executescript(SCHEMA)
        self._pool = None if sync else ThreadPoolExecutor(max_workers=2, thread_name_prefix="push")

    # --- storage ---
    def subscribe(self, endpoint: str, p256dh: str, auth: str, prefs: dict | None = None):
        merged = default_prefs()
        merged.update({k: bool(v) for k, v in (prefs or {}).items() if k in EVENTS})
        self.db.execute(
            "INSERT INTO push_subs(endpoint,p256dh,auth,prefs) VALUES(?,?,?,?) "
            "ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth, prefs=excluded.prefs",
            (endpoint, p256dh, auth, json.dumps(merged)))
        return merged

    def unsubscribe(self, endpoint: str):
        self.db.execute("DELETE FROM push_subs WHERE endpoint=?", (endpoint,))

    def get_prefs(self, endpoint: str) -> dict | None:
        r = self.db.one("SELECT prefs FROM push_subs WHERE endpoint=?", (endpoint,))
        return {**default_prefs(), **json.loads(r["prefs"])} if r else None

    def set_prefs(self, endpoint: str, prefs: dict) -> dict | None:
        cur = self.get_prefs(endpoint)
        if cur is None:
            return None
        cur.update({k: bool(v) for k, v in prefs.items() if k in EVENTS})
        self.db.execute("UPDATE push_subs SET prefs=? WHERE endpoint=?", (json.dumps(cur), endpoint))
        return cur

    def count(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM push_subs")["n"]

    def has_subscribers(self) -> bool:
        return self.count() > 0

    # --- sending ---
    def _send_one(self, sub: dict, payload: str) -> bool:
        """Returns False when the subscription is dead (and prunes it)."""
        info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
        try:
            webpush(info, data=payload, vapid_private_key=self.keys.vapid,
                    vapid_claims={"sub": self.keys.subject}, ttl=3600, timeout=10)
            return True
        except WebPushException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (404, 410):
                log.info("pruning dead push subscription (HTTP %s)", status)
                self.unsubscribe(sub["endpoint"])
                return False
            log.warning("push failed: %s", e)
            return True
        except Exception as e:  # network trouble etc.: keep the subscription
            log.warning("push failed: %s", e)
            return True

    def _deliver(self, subs: list[dict], payload: dict) -> int:
        body = json.dumps(payload)
        return sum(1 for s in subs if self._send_one(s, body))

    def notify(self, event: str, title: str, body: str = "", url: str = "/", tag: str | None = None):
        """Fan an event out to every subscription that has it enabled. Never raises."""
        if event not in EVENTS:
            return
        try:
            subs = [s for s in self.db.all("SELECT * FROM push_subs")
                    if {**default_prefs(), **json.loads(s["prefs"])}.get(event)]
            if not subs:
                return
            payload = {"event": event, "title": title, "body": body, "url": url, "tag": tag or event}
            if self._pool:
                self._pool.submit(self._deliver, subs, payload)
            else:
                self._deliver(subs, payload)
        except Exception as e:
            log.warning("notify failed: %s", e)

    def send_test(self, endpoint: str) -> bool:
        sub = self.db.one("SELECT * FROM push_subs WHERE endpoint=?", (endpoint,))
        if not sub:
            return False
        self._deliver([sub], {"event": "test", "title": "uckslice", "body": "Test notification: push works.",
                              "url": "/settings/notifications", "tag": "test"})
        return True

    def close(self):
        if self._pool:
            self._pool.shutdown(wait=False)


# --- HTTP ---
class Keys(BaseModel):
    p256dh: str
    auth: str


class Subscription(BaseModel):
    endpoint: str
    keys: Keys


class SubscribeBody(BaseModel):
    subscription: Subscription
    prefs: dict[str, bool] | None = None


class EndpointBody(BaseModel):
    endpoint: str


class PrefsBody(BaseModel):
    endpoint: str
    prefs: dict[str, bool]


from .auth import identity  # noqa: E402

router = APIRouter(prefix="/api/push")


def _svc(request: Request) -> PushService:
    return request.app.state.push


@router.get("/vapid-public-key")
def vapid_public_key(request: Request):
    return {"public_key": _svc(request).keys.public_key}


@router.get("/events")
def events():
    return [{"key": k, "label": v} for k, v in EVENTS.items()]


@router.post("/subscribe")
def subscribe(body: SubscribeBody, request: Request):
    s = body.subscription
    prefs = _svc(request).subscribe(s.endpoint, s.keys.p256dh, s.keys.auth, body.prefs)
    identity.record_push_owner(request.app.state.db, s.endpoint, identity.request_user(request))
    return {"prefs": prefs}


@router.post("/unsubscribe", status_code=204)
def unsubscribe(body: EndpointBody, request: Request):
    _svc(request).unsubscribe(body.endpoint)


@router.post("/status")
def status(body: EndpointBody, request: Request):
    prefs = _svc(request).get_prefs(body.endpoint)
    return {"subscribed": prefs is not None, "prefs": prefs}


@router.put("/prefs")
def put_prefs(body: PrefsBody, request: Request):
    prefs = _svc(request).set_prefs(body.endpoint, body.prefs)
    if prefs is None:
        raise HTTPException(404, "unknown subscription")
    return {"prefs": prefs}


@router.post("/test")
def test(body: EndpointBody, request: Request):
    if not _svc(request).send_test(body.endpoint):
        raise HTTPException(404, "unknown subscription")
    return {"sent": True}


def build_service(db: DB, data_dir: Path, sync: bool = False) -> PushService:
    keys = VapidKeys(data_dir / "vapid_private.pem", os.environ.get("UCKSLICE_VAPID_PRIVATE_KEY"),
                     os.environ.get("UCKSLICE_VAPID_SUBJECT"))
    return PushService(db, keys, sync=sync)

