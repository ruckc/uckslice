"""Single-worker job queue: one slice at a time."""
import json
import logging
import os
import queue
import threading
from pathlib import Path

from . import benchmarks, catalog
from .db import DB
from .engine.base import EngineAdapter, SliceError, SliceRequest
from .profiles import ProfileError, ProfileStore
from .settings_api import apply_to_profile, load_catalog

log = logging.getLogger("uckslice.jobs")


class JobQueue:
    def __init__(self, db: DB, engine: EngineAdapter, profiles: ProfileStore, data_dir: Path):
        self.db, self.engine, self.profiles, self.data_dir = db, engine, profiles, data_dir
        self.notifier = None  # PushService; set by the app (optional)
        self.q: queue.Queue[int | None] = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        # re-queue work interrupted by a restart
        for r in self.db.all("SELECT id FROM jobs WHERE status IN ('queued','slicing') ORDER BY id"):
            self.db.execute("UPDATE jobs SET status='queued' WHERE id=?", (r["id"],))
            self.q.put(r["id"])
        self.thread.start()

    def stop(self):
        self.q.put(None)
        self.thread.join(timeout=5)

    def submit(self, job_id: int):
        self.q.put(job_id)

    def _run(self):
        while (jid := self.q.get()) is not None:
            try:
                self._process(jid)
            except Exception as e:  # never kill the worker
                self._fail(jid, f"internal error: {e}")

    def _fail(self, jid, msg):
        self.db.execute("UPDATE jobs SET status='failed', error=?, finished_at=CURRENT_TIMESTAMP WHERE id=?", (msg, jid))
        self._notify("slice_failed", "Slice failed", jid, msg[:200])

    def _notify(self, event, title, jid, body=""):
        if not self.notifier:
            return
        j = self.db.one("SELECT model_name FROM jobs WHERE id=?", (jid,)) or {}
        self.notifier.notify(event, title, f"{j.get('model_name', '')} {body}".strip(), f"/jobs/{jid}", f"job-{jid}")

    def _process(self, jid: int):
        job = self.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not job:
            return
        self.db.execute("UPDATE jobs SET status='slicing' WHERE id=?", (jid,))
        if job.get("overprint"):  # one slice of every colour, turned into colour phases (overprint_api)
            from . import overprint_api
            done = overprint_api.process(self, job)
            if done is None:
                return
            return self._finish(jid, *done)
        try:
            prof = self.profiles.resolve(job["printer"], job["nozzle"], job["filament"], bool(job["brick_layers"]))
        except ProfileError as e:
            return self._fail(jid, str(e))
        overrides = {}
        eff = json.loads(job.get("effective_overrides") or "{}")  # derived chain + per-job overrides (#22/#23)
        if eff:
            try:
                prof = apply_to_profile(load_catalog(self.profiles.root), prof, eff)
            except (KeyError, OSError, ValueError) as e:
                return self._fail(jid, f"cannot apply overrides: {e}")
        job_dir = self.data_dir / "jobs" / str(jid)
        req = SliceRequest(Path(job["model_path"]), job_dir / "out", prof, overrides,
                           keep_position=bool(job.get("placed")))
        # the exact settings handed to the slicer, kept with the G-code (catalog: compare versions)
        settings_sha = catalog.write_settings(job_dir, prof.machine, prof.process, prof.filament)
        try:
            res = self.engine.slice(req)
        except SliceError as e:
            return self._fail(jid, str(e))
        if job.get("benchmark"):  # calibration run: apply the sweep (temperatures, K, retraction, flow) to the G-code
            try:
                edit = benchmarks.postprocess(res.gcode_path, json.loads(job["benchmark"]))
            except (benchmarks.BenchmarkError, OSError) as e:
                return self._fail(jid, f"benchmark: {getattr(e, 'message', e)}")
            log.info("job %s: benchmark applied (%s)", jid, edit)
        self._finish(jid, settings_sha, res)

    def _finish(self, jid, settings_sha, res):
        try:
            facts = catalog.gcode_facts(res.gcode_path)
        except OSError as e:
            log.warning("job %s: cannot read G-code facts: %s", jid, e)
            facts = {"sha256": None, "meta": {}}
        self.db.execute("UPDATE jobs SET status='done', gcode_path=?, log=?, finished_at=CURRENT_TIMESTAMP, "
                        "slicer_version=?, engine_image=?, settings_sha256=?, gcode_sha256=?, gcode_meta=? WHERE id=?",
                        (str(res.gcode_path), res.log[-5000:], facts["meta"].get("slicer_version"),
                         os.environ.get("UCKSLICE_ENGINE_IMAGE"), settings_sha, facts["sha256"],
                         json.dumps(facts["meta"]), jid))
        self._notify("slice_finished", "Slice finished", jid)
