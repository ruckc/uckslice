"""Background OctoPrint uploads (#29): one worker thread, separate from the slicing queue so a slow
upload never blocks slicing (and vice versa). Status lives in jobs.send_status."""
import logging
import queue
import threading
from pathlib import Path

from . import octoprint

log = logging.getLogger("uckslice.send")


class SendError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class SendQueue:
    def __init__(self, db, box, printers: dict):
        self.db, self.box, self.printers = db, box, printers
        self.notifier = None  # PushService; set by the app (optional)
        self.q: queue.Queue[int | None] = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        # re-queue uploads interrupted by a restart
        for r in self.db.all("SELECT id FROM jobs WHERE send_status IN ('queued','sending') ORDER BY id"):
            self.db.execute("UPDATE jobs SET send_status='queued' WHERE id=?", (r["id"],))
            self.q.put(r["id"])
        self.thread.start()

    def stop(self):
        self.q.put(None)
        self.thread.join(timeout=5)

    def printer_target(self, pid: str) -> tuple[str, str]:
        cfg = self.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
        url = cfg.get("octoprint_url") or self.printers[pid].get("octoprint_url")
        if not cfg.get("api_key_enc") or not url:
            raise SendError(409, "printer has no OctoPrint URL/API key configured")
        return url, self.box.decrypt(cfg["api_key_enc"])

    def enqueue(self, jid: int, pid: str) -> None:
        """Validate, mark queued and hand to the worker. Raises SendError (404/409/422)."""
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise SendError(404, "no such job")
        if pid not in self.printers:
            raise SendError(422, "unknown printer")
        if j["status"] != "done" or not j["gcode_path"] or not Path(j["gcode_path"]).is_file():
            raise SendError(409, f"job is {j['status']}, not done")
        self.printer_target(pid)
        n = self.db.execute(
            "UPDATE jobs SET send_status='queued', send_error=NULL, send_printer=? "
            "WHERE id=? AND COALESCE(send_status,'') NOT IN ('queued','sending')", (pid, jid))
        if not n:
            raise SendError(409, "an upload for this job is already in progress")
        self.q.put(jid)

    def _run(self):
        while (jid := self.q.get()) is not None:
            try:
                self._process(jid)
            except Exception as e:  # never kill the worker
                log.exception("send worker error")
                self._fail(jid, f"internal error: {e}")

    def _fail(self, jid: int, msg: str):
        n = self.db.execute("UPDATE jobs SET send_status='failed', send_error=? WHERE id=?", (msg[:500], jid))
        if n and self.notifier:
            j = self.db.one("SELECT model_name FROM jobs WHERE id=?", (jid,)) or {}
            self.notifier.notify("upload_failed", "Upload to printer failed",
                                 f"{j.get('model_name', '')} {msg[:200]}".strip(), f"/jobs/{jid}", f"upload-{jid}")

    def _process(self, jid: int):
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j or j["send_status"] != "queued":
            return  # deleted meanwhile
        pid = j["send_printer"] or j["printer"]
        self.db.execute("UPDATE jobs SET send_status='sending' WHERE id=?", (jid,))
        try:
            url, key = self.printer_target(pid)
            octoprint.upload_gcode(url, key, Path(j["gcode_path"]), Path(j["model_name"]).stem + ".gcode")
        except SendError as e:
            return self._fail(jid, e.message)
        except octoprint.OctoPrintError as e:
            return self._fail(jid, str(e))
        n = self.db.execute("UPDATE jobs SET send_status='sent', sent=TRUE, send_error=NULL, "
                            "sent_at=now() WHERE id=?", (jid,))
        if n and self.notifier:
            self.notifier.notify("upload_done", f"Uploaded to {self.printers[pid]['name']}",
                                 f"{j['model_name']} is selected; start it on OctoPrint.", f"/jobs/{jid}", f"upload-{jid}")
