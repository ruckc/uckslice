"""Follows uckprint's GET /events (SSE): logs prints of uckslice's jobs in the catalog and sends push notifications.

One long-lived connection, reconnecting with Last-Event-ID (uckprint replays what was missed from its ring buffer)
and a capped backoff. The position survives restarts (app_state). On start and after `resync` (the position is too old
for the ring buffer) it reconciles the print log from GET /jobs?source_system=uckslice&updated_since=..., so a print
that ended while uckslice was down still gets its outcome. uckprint itself flips readiness to needs_reset when a print
ends; this only tells people. UCKSLICE_UCKPRINT_EVENTS=0 disables it."""
import collections
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from . import catalog
from .push import PushService
from .uckprint import NotConfigured, Uckprint, UckprintError

log = logging.getLogger("uckslice.uckprint_events")

ACTIVE = {"starting", "printing"}
ENDED = {"completed", "failed", "cancelled"}
K_LAST_ID, K_SYNCED = "uckprint_last_event_id", "uckprint_synced_at"
FIRST_SYNC_DAYS = 30


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class UckprintWatcher:
    def __init__(self, db, uckprint: Uckprint, printers: dict, push: PushService, enabled: bool = True):
        self.db, self.up, self.printers, self.push = db, uckprint, printers, push
        self.enabled = enabled and uckprint.configured
        self.last_id: str | None = self._get(K_LAST_ID)
        self._saved_at = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._console: dict[str, collections.deque] = {}  # printer -> (epoch, line), the last 200
        self.renderer = None  # timelapse.Renderer, set by the app

    def console_since(self, pid: str, since: float) -> list[dict]:
        return [{"at": t, "line": ln} for t, ln in list(self._console.get(pid, ())) if t > since]

    # --- persisted position ---------------------------------------------------------------------
    def _get(self, key: str) -> str | None:
        r = self.db.one("SELECT value FROM app_state WHERE key=?", (key,))
        return r["value"] if r else None

    def _set(self, key: str, value: str | None) -> None:
        self.db.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE "
                        "SET value=excluded.value, updated_at=now()", (key, value))

    def _save_position(self, force: bool = False) -> None:
        if self.last_id and (force or time.monotonic() - self._saved_at > 30):
            self._set(K_LAST_ID, self.last_id)
            self._saved_at = time.monotonic()

    # --- lifecycle ----------------------------------------------------------------------------
    def start(self):
        if self.enabled:
            self._thread.start()

    def stop(self):
        self._stop.set()  # the stream notices on its next line (a ping arrives every 15 s); the thread is a daemon
        if self.enabled:
            try:
                self._save_position(force=True)
            except Exception:  # the pool may already be closing
                pass

    def reconcile(self) -> int:
        """Bring the print log up to date from uckprint's job list. Returns how many jobs were looked at."""
        since = self._get(K_SYNCED) or (datetime.now(timezone.utc) - timedelta(days=FIRST_SYNC_DAYS)).isoformat(
            timespec="seconds").replace("+00:00", "Z")
        started = _now()
        jobs = self.up.jobs_since("uckslice", since)
        for j in jobs:
            catalog.record_uckprint_job(self.db, j)
        self._set(K_SYNCED, started)
        return len(jobs)

    def _run(self):
        delay, synced = 1.0, False
        while not self._stop.is_set():
            resync = False
            try:
                if not synced:
                    n = self.reconcile()
                    log.info("print log reconciled from uckprint (%d jobs)", n)
                    synced = True
                for eid, ev, data in self.up.events(self.last_id, stop=self._stop.is_set):
                    delay = 1.0
                    if eid:
                        self.last_id = eid
                    if ev == "resync":
                        synced, resync = False, True  # missed events: reconcile, then follow from here
                        self.last_id = eid
                        self._save_position(force=True)
                        break
                    self.handle(ev, data)
                    self._save_position(force=ev.startswith("job."))
            except NotConfigured:
                return
            except UckprintError as e:
                log.warning("%s; retrying in %.0fs", e.message, delay)
            except Exception:  # never kill the watcher
                log.exception("event handling failed")
            if resync:
                continue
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

    def _log_print(self, data: dict) -> None:
        to = data.get("to")
        end_reason = None
        ref = data.get("source_ref") or ""
        if to in ENDED and ref.startswith("uckslice:"):
            try:
                j = self.up.job(data["job_id"])
                end_reason = j.get("end_reason") or j.get("error")
            except (UckprintError, KeyError):
                pass
        catalog.record_uckprint_state(self.db, data.get("job_id"), data.get("printer"), ref, to, data.get("at"),
                                      end_reason)

    def _timelapse(self, ujid: str) -> None:
        """Render the print's timelapse if uckprint recorded frames (failed and cancelled prints too)."""
        try:
            if ((self.up.job(ujid).get("timelapse") or {}).get("frames") or 0) > 0:
                self.renderer.start(ujid)
        except Exception:
            log.exception("timelapse for %s", ujid)

    def _swap(self, data: dict) -> None:
        """An overprint job waits at a colour swap (uckprint >= 0.7): tell people which colour to load."""
        sw = data.get("filament_swap")
        if not isinstance(sw, dict) or not sw.get("color"):
            return  # the swap is over
        pid = data.get("printer")
        pname = self.printers.get(pid, {}).get("name", pid or "the printer")
        n = f" (swap {sw.get('index')} of {sw.get('count')})" if sw.get("index") and sw.get("count") else ""
        self.push.notify("filament_swap", f"Load {sw['color']} on {pname}{n}",
                         "Load the filament, purge with Extrude, then Resume", "/printers", f"print-{pid}")

    def handle(self, ev: str, data: dict) -> None:
        if ev == "printer.console":
            line = data.get("line")
            if data.get("printer") and isinstance(line, str):
                self._console.setdefault(data["printer"], collections.deque(maxlen=200)).append((time.time(), line))
            return
        if ev == "job.filament_swap":
            self._swap(data)
            return
        if ev != "job.state":
            return
        try:
            self._log_print(data)
        except Exception:
            log.exception("could not log print %s", data.get("job_id"))
        if data.get("to") in ENDED and self.renderer and data.get("job_id"):
            threading.Thread(target=self._timelapse, args=(data["job_id"],), daemon=True).start()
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
