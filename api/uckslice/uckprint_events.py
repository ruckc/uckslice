"""Follows uckprint's GET /events (SSE) and turns job state changes into push notifications.

One long-lived connection, reconnecting with Last-Event-ID (uckprint replays what was missed from its ring buffer)
and a capped backoff. uckprint itself flips readiness to needs_reset when a print ends; this only tells people.
UCKSLICE_UCKPRINT_EVENTS=0 disables it."""
import logging
import threading

from .push import PushService
from .uckprint import NotConfigured, Uckprint, UckprintError

log = logging.getLogger("uckslice.uckprint_events")

ACTIVE = {"starting", "printing"}
ENDED = {"completed", "failed", "cancelled"}


class UckprintWatcher:
    def __init__(self, db, uckprint: Uckprint, printers: dict, push: PushService, enabled: bool = True):
        self.db, self.up, self.printers, self.push = db, uckprint, printers, push
        self.enabled = enabled and uckprint.configured
        self.last_id: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        if self.enabled:
            self._thread.start()

    def stop(self):
        self._stop.set()  # the stream notices on its next line (a ping arrives every 15 s); the thread is a daemon

    def _run(self):
        delay = 1.0
        while not self._stop.is_set():
            try:
                for eid, ev, data in self.up.events(self.last_id, stop=self._stop.is_set):
                    delay = 1.0
                    if eid:
                        self.last_id = eid
                    self.handle(ev, data)
            except NotConfigured:
                return
            except UckprintError as e:
                log.warning("%s; retrying in %.0fs", e.message, delay)
            except Exception:  # never kill the watcher
                log.exception("event handling failed")
            if self._stop.wait(delay):
                return
            delay = min(delay * 2, 60)

    def _job_name(self, data: dict) -> str:
        ref = data.get("source_ref") or ""
        if ref.startswith("uckslice:") and ref[9:].isdigit():
            j = self.db.one("SELECT model_name FROM jobs WHERE id=?", (int(ref[9:]),))
            if j:
                return j["model_name"]
        try:
            return self.up.job(data["job_id"]).get("name") or "print"
        except (UckprintError, KeyError):
            return "print"

    def handle(self, ev: str, data: dict) -> None:
        if ev != "job.state":
            return  # resync: nothing to catch up on, notifications are best effort
        pid, frm, to = data.get("printer"), data.get("from"), data.get("to")
        p = self.printers.get(pid, {})
        pname = p.get("name", pid)
        tag = f"print-{pid}"
        notify = self.push.notify
        if to == "printing" and frm in ("queued", "held", "starting"):
            notify("print_started", f"Print started on {pname}", self._job_name(data), "/printers", tag)
        elif to == "paused":
            notify("print_paused", f"Print paused on {pname}", self._job_name(data), "/printers", tag)
        elif to == "printing" and frm in ("paused", "pausing"):
            notify("print_resumed", f"Print resumed on {pname}", self._job_name(data), "/printers", tag)
        elif to in ENDED and frm in ACTIVE | {"paused", "pausing", "cancelling"}:
            name = self._job_name(data)
            if to == "completed":
                notify("print_finished", f"Print finished on {pname}", name, "/printers", tag)
                reset = f"{pname} finished: clear the bed"
            else:
                notify("print_failed", f"Print {to} on {pname}", name, "/printers", tag)
                reset = f"{pname} print {to}: clear the bed"
            notify("needs_reset", f"{pname} needs reset", reset, "/printers", f"reset-{pid}")
