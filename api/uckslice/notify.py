"""Pluggable notification hook. Default is a no-op; the push/notification module installs a real sender.

Contract (keep tiny): `notify(event: str, payload: dict) -> None`, must not raise, may be called from any thread.
Events emitted so far: "operator_request" (payload: id, printer, action, message)."""
import logging
from collections.abc import Callable

log = logging.getLogger("uckslice.notify")
_sender: Callable[[str, dict], None] | None = None


def set_notifier(fn: Callable[[str, dict], None] | None) -> None:
    global _sender
    _sender = fn


def notify(event: str, payload: dict) -> None:
    if _sender is None:
        return
    try:
        _sender(event, payload)
    except Exception:  # a broken notifier must never break the caller
        log.exception("notifier failed for %s", event)
