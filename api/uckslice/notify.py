"""Generic notification entry point for other modules: notify(event, payload).

payload keys (all optional): title, body, url, tag. Events are the keys in push.EVENTS, e.g.
"needs_reset" or "operator_action_requested" (the caller supplies title/body, e.g.
{"title": "Ender 5: load PETG 0.4", "body": "..."}). Synchronous, never raises.
Uses the PushService registered by the app at startup (set_service); a no-op before that.
"""
import logging

log = logging.getLogger("uckslice.notify")
_service = None


def set_service(svc) -> None:
    global _service
    _service = svc


def notify(event: str, payload: dict) -> None:
    try:
        if _service is None:
            return
        payload = payload or {}
        _service.notify(event, payload.get("title") or "uckslice", payload.get("body", ""),
                        payload.get("url", "/"), payload.get("tag"))
    except Exception as e:
        log.warning("notify(%s) failed: %s", event, e)
