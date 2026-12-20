"""Lightweight OctoPrint watcher: polls /api/job and /api/printer and notifies on state transitions.

Enabled by default; UCKSLICE_OCTOPRINT_POLL=0 disables it, UCKSLICE_OCTOPRINT_POLL_INTERVAL sets the
seconds between polls (default 10). It only polls while at least one push subscription exists, and
skips printers without an OctoPrint URL or API key.
"""
import logging
import os
import threading
from collections.abc import Callable

import httpx

from .push import PushService

log = logging.getLogger("uckslice.octoprint_events")

IDLE, PRINTING, PAUSED = "idle", "printing", "paused"


def classify(printer: dict) -> str | None:
    """Map OctoPrint /api/printer to idle/printing/paused. None when the printer is not connected."""
    flags = (printer.get("state") or {}).get("flags") or {}
    if flags.get("paused") or flags.get("pausing"):
        return PAUSED
    if flags.get("printing") or flags.get("cancelling"):
        return PRINTING
    if flags.get("operational") or flags.get("ready"):
        return IDLE
    return None


PrintEndCallback = Callable[[str, str], None]  # (printer_id, "finished" | "failed" | "cancelled")


class OctoPrintWatcher:
    def __init__(self, db, box, printers: dict, push: PushService, interval: float = 10.0, enabled: bool = True,
                 client: httpx.Client | None = None):
        self.db, self.box, self.printers, self.push = db, box, printers, push
        self.interval, self.enabled = interval, enabled
        self.client = client or httpx.Client(timeout=5)
        self.cancelled: set[str] = set()
        self.print_end_callbacks: list[PrintEndCallback] = []
        self.prev: dict[str, str] = {}
        self.completion: dict[str, float] = {}
        with db.lock:  # last seen state survives restarts so a print that ended meanwhile is still reported
            db.conn.execute("CREATE TABLE IF NOT EXISTS watcher_state (printer TEXT PRIMARY KEY, state TEXT, completion REAL)")
            db.conn.commit()
        for r in db.all("SELECT * FROM watcher_state"):
            self.persisted = getattr(self, "persisted", {})
            self.persisted[r["printer"]] = (r["state"], r["completion"] or 0)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @classmethod
    def from_env(cls, db, box, printers, push):
        return cls(db, box, printers, push,
                   interval=float(os.environ.get("UCKSLICE_OCTOPRINT_POLL_INTERVAL", "10")),
                   enabled=os.environ.get("UCKSLICE_OCTOPRINT_POLL", "1") != "0")

    def on_print_end(self, cb: PrintEndCallback):
        """Register cb(printer_id, outcome) called on print end transitions (e.g. a readiness gate)."""
        self.print_end_callbacks.append(cb)
        return cb

    def _print_ended(self, pid: str, outcome: str):
        for cb in list(self.print_end_callbacks):
            try:
                cb(pid, outcome)
            except Exception as e:
                log.warning("on_print_end callback failed: %s", e)

    def start(self):
        if self.enabled:
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)
        self.client.close()

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.poll_once()
            except Exception as e:  # never kill the watcher
                log.warning("poll failed: %s", e)

    def _creds(self, pid: str):
        cfg = self.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
        url = cfg.get("octoprint_url") or self.printers[pid].get("octoprint_url")
        if not url or not cfg.get("api_key_enc"):
            return None
        return url.rstrip("/"), self.box.decrypt(cfg["api_key_enc"])

    def poll_once(self):
        if not self.push.has_subscribers():
            self.prev.clear()  # re-baseline when someone subscribes again
            return
        for pid in self.printers:
            creds = self._creds(pid)
            if not creds:
                continue
            try:
                self._poll_printer(pid, *creds)
            except (httpx.HTTPError, ValueError) as e:
                log.debug("%s unreachable: %s", pid, e)  # keep the previous state

    def _poll_printer(self, pid: str, url: str, key: str):
        h = {"X-Api-Key": key}
        pr = self.client.get(url + "/api/printer", headers=h)
        if pr.status_code == 409:  # printer not connected to OctoPrint
            return
        pr.raise_for_status()
        pj = pr.json()
        state = classify(pj)
        if ((pj.get("state") or {}).get("flags") or {}).get("cancelling"):
            self.cancelled.add(pid)
        job = self.client.get(url + "/api/job", headers=h)
        job.raise_for_status()
        jd = job.json()
        name = ((jd.get("job") or {}).get("file") or {}).get("name") or "print"
        completion = (jd.get("progress") or {}).get("completion")
        if state is None:
            return
        prev = self.prev.get(pid)
        if prev is None:  # first poll since start: fall back to the state saved before a restart
            saved = getattr(self, "persisted", {}).pop(pid, None)
            if saved:
                prev = saved[0]
                self.completion[pid] = saved[1]
        self.prev[pid] = state
        if state in (PRINTING, PAUSED) and completion is not None:
            self.completion[pid] = completion
        if prev != state or state != IDLE:
            self.db.execute("INSERT INTO watcher_state(printer,state,completion) VALUES(?,?,?) ON CONFLICT(printer) "
                            "DO UPDATE SET state=excluded.state, completion=excluded.completion",
                            (pid, state, self.completion.get(pid, 0)))
        pname = self.printers[pid].get("name", pid)
        link = self.printers[pid].get("public_path") or "/"
        tag = f"print-{pid}"
        if prev is None or prev == state:
            return
        if prev == IDLE and state == PRINTING:
            self.cancelled.discard(pid)
            self.completion[pid] = completion or 0
            self.push.notify("print_started", f"Print started on {pname}", name, link + "/", tag)
        elif prev == PRINTING and state == PAUSED:
            self.push.notify("print_paused", f"Print paused on {pname}", name, link + "/", tag)
        elif prev in (PRINTING, PAUSED) and state == IDLE:
            done = max(completion or 0, self.completion.get(pid, 0)) >= 99.9
            was_cancelled = pid in self.cancelled
            outcome = "finished" if done and not was_cancelled else "cancelled" if was_cancelled else "failed"
            if outcome == "finished":
                self.push.notify("print_finished", f"Print finished on {pname}", name, link + "/", tag)
                reset = f"{pname} finished: clear the bed"
            else:
                self.push.notify("print_failed", f"Print failed or cancelled on {pname}", name, link + "/", tag)
                reset = f"{pname} print {outcome}: clear the bed"
            self.push.notify("needs_reset", f"{pname} needs reset", reset, link + "/", f"reset-{pid}")
            self.cancelled.discard(pid)
            self._print_ended(pid, outcome)
        elif prev == PAUSED and state == PRINTING:
            self.push.notify("print_resumed", f"Print resumed on {pname}", name, link + "/", tag)
