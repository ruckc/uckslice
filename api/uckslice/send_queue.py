"""Background sends to uckprint (#29): one worker thread, separate from the slicing queue so a slow upload
never blocks slicing (and vice versa). Status lives in jobs.send_status.

A send creates a HELD uckprint job (`hold=true`): it is uploaded and queued but never starts by itself. Starting is
start_print's job (or a human in uckprint), and uckprint refuses it unless the printer is ready with the right
filament and nozzle. A print (`start=True`, the web's Print button after the person confirmed the printer is ready)
submits it not held, so uckprint starts it once the printer is idle, ready and matches. The Idempotency-Key includes jobs.send_key, a random value set per send: a retry after a restart
reuses the uckprint job, a deliberate resend creates a new one, and job ids reused after a database reset can't collide
with keys uckprint already holds (it keeps them permanently)."""
import json
import logging
import queue
import threading
import tempfile
import uuid
from pathlib import Path

from . import timelapse
from .uckprint import Uckprint, UckprintError

log = logging.getLogger("uckslice.send")


class SendError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class SendQueue:
    def __init__(self, db, uckprint: Uckprint, printers: dict, public_url: str | None = None):
        self.db, self.up, self.printers = db, uckprint, printers
        self.public_url = (public_url or "").rstrip("/")
        self.notifier = None  # PushService; set by the app (optional)
        self.q: queue.Queue[int | None] = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        # re-queue uploads interrupted by a restart (same send_key: the Idempotency-Key dedupes)
        for r in self.db.all("SELECT id FROM jobs WHERE send_status IN ('queued','sending') ORDER BY id"):
            self.db.execute("UPDATE jobs SET send_status='queued' WHERE id=?", (r["id"],))
            self.q.put(r["id"])
        self.thread.start()

    def stop(self):
        self.q.put(None)
        self.thread.join(timeout=5)

    def enqueue(self, jid: int, pid: str, actor: str | None = None, start: bool = False,
                timelapse: bool = False) -> None:
        """Validate, mark queued and hand to the worker. Raises SendError (404/409/422)."""
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise SendError(404, "no such job")
        if pid not in self.printers:
            raise SendError(422, "unknown printer")
        if pid != j["printer"]:
            # G-code is made for one printer (bed, kinematics, start G-code, toolhead): never another
            sliced_for = self.printers.get(j["printer"], {}).get("name", j["printer"])
            raise SendError(422, f"job {jid} was sliced for {sliced_for}; slice the model again for "
                                 f"{self.printers[pid]['name']}")
        if j["status"] != "done" or not j["gcode_path"] or not Path(j["gcode_path"]).is_file():
            raise SendError(409, f"job is {j['status']}, not done")
        tool = j.get("tool") or "fdm"
        if tool not in (self.printers[pid].get("tools") or ["fdm"]):
            raise SendError(422, f"{self.printers[pid]['name']} has no {tool} toolhead")
        if not self.up.configured:
            raise SendError(409, "uckprint is not configured (UCKSLICE_UCKPRINT_URL / UCKSLICE_UCKPRINT_TOKEN)")
        n = self.db.execute(
            "UPDATE jobs SET send_status='queued', send_error=NULL, send_printer=?, send_actor=?, send_key=?, "
            "send_start=?, send_timelapse=?, uckprint_job_id=NULL WHERE id=? "
            "AND COALESCE(send_status,'') NOT IN ('queued','sending')",
            (pid, actor, uuid.uuid4().hex[:16], start, timelapse, jid))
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

    def job_spec(self, j: dict, pid: str) -> dict:
        if j.get("tool") == "laser":  # uckprint: no nozzle/filament; laser_w (if the preset names one) must match
            lz = json.loads(j.get("laser") or "{}")
            req = {"tool": "laser", **({"laser_w": lz["laser_w"]} if lz.get("laser_w") else {})}
        elif j.get("tool") == "cnc":  # uckprint checks the declared bit and the part order (requirements)
            c = json.loads(j.get("cnc") or "{}")
            req = {"tool": "cnc", "bit": {k: v for k, v in c["bit"].items() if v is not None}}
            if c.get("sequence"):
                req["sequence"] = {k: v for k, v in c["sequence"].items() if v is not None}
        else:
            req = {"nozzle": j["nozzle"], "filament": j["filament"]}
        name = Path(j["model_name"]).stem
        if j.get("tool") == "cnc" and (sq := json.loads(j.get("cnc") or "{}").get("sequence")):
            name += f" {sq['index'] + 1}/{sq['count']}" + (f" {sq['label']}" if sq.get("label") else "")
        spec = {"printer": pid, "name": name, "hold": not j.get("send_start"), "requirements": req,
                "source": {"system": "uckslice", "ref": str(j["id"])}}
        if j.get("tool") == "cnc":
            c = json.loads(j.get("cnc") or "{}")
            spec["metadata"] = {"cnc": {k: c.get(k) for k in ("spindle_rpm", "stock_mm", "origin", "material")}}
            if c.get("estimated_time_s") is not None:
                spec["metadata"]["estimated_time_s"] = c["estimated_time_s"]
            elif (c.get("analysis") or {}).get("estimated_s"):
                spec["metadata"]["estimated_time_s"] = c["analysis"]["estimated_s"]
        if self.public_url:
            spec["source"]["url"] = f"{self.public_url}/jobs/{j['id']}"
        return spec

    def _process(self, jid: int):
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j or j["send_status"] != "queued":
            return  # deleted meanwhile
        pid = j["send_printer"] or j["printer"]
        self.db.execute("UPDATE jobs SET send_status='sending' WHERE id=?", (jid,))
        gcode = Path(j["gcode_path"])
        try:
            with tempfile.TemporaryDirectory() as td:
                if j.get("send_timelapse"):  # a frame at every layer change (timelapse.py)
                    tl = Path(td) / gcode.name
                    if not timelapse.inject(gcode, tl):
                        return self._fail(jid, "timelapse: no layer changes found in the G-code")
                    gcode = tl
                out = self.up.submit_job(gcode, Path(j["model_name"]).stem + ".gcode",
                                         self.job_spec(j, pid), f"uckslice-job-{jid}-{j['send_key']}",
                                         actor=j["send_actor"])
        except UckprintError as e:
            return self._fail(jid, e.message)
        n = self.db.execute("UPDATE jobs SET send_status='sent', sent=TRUE, send_error=NULL, uckprint_job_id=?, "
                            "sent_at=now() WHERE id=?", (out.get("id"), jid))
        if n and self.notifier and not j.get("send_start"):  # a print reports its start and end instead
            self.notifier.notify("upload_done", f"Queued on {self.printers[pid]['name']}",
                                 f"{j['model_name']} is held in uckprint's queue; it starts only when released.",
                                 f"/jobs/{jid}", f"upload-{jid}")
