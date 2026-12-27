"""Layer timelapses (Ender 5): uckslice puts TIMELAPSE_FRAME into the G-code at each layer change when a print is
sent with a timelapse; uckprint's Klipper macro parks the head out of the shot (no extra retraction: the slicer has
already retracted for the layer change, and the Microswiss NG allows 1.5 mm in all), signals, and uckprint keeps a
camera frame. After the print ends uckslice fetches the frames (GET /jobs/{id}/timelapse.tar), renders an MP4 with
ffmpeg here (the Pi keeps its CPU for Klipper), stores it with the print and frees the Pi's disk
(DELETE /jobs/{id}/timelapse). uckprint refuses TIMELAPSE_FRAME on a printer without the macro (422), so a stale
switch cannot stop a print."""
import io
import logging
import re
import subprocess
import tarfile
import tempfile
import threading
from pathlib import Path

from .uckprint import Uckprint, UckprintError

log = logging.getLogger(__name__)
MARK = b"TIMELAPSE_FRAME\n"
LAYER = re.compile(rb"^;\s*LAYER_CHANGE\b")
LOOKAHEAD = 40  # lines after ;LAYER_CHANGE in which the layer change G-code (and its retract) runs


def inject(src: Path, dst: Path) -> int:
    """Copy G-code adding TIMELAPSE_FRAME once per layer: after the layer change's `G92 E0` (the profile's
    layer_change_gcode, so after the slicer's layer-change retract and Z move), else before the layer's first
    extrusion, else LOOKAHEAD lines on. Returns the number of frames asked for."""
    n, pending = 0, -1  # pending: lines seen since ;LAYER_CHANGE, -1 = none
    with open(src, "rb") as i, open(dst, "wb") as o:
        for line in i:
            s = line.strip()
            if pending >= 0:
                extrudes = s[:3] in (b"G1 ", b"G2 ", b"G3 ") and b" E" in s and b" E-" not in s
                if extrudes or pending >= LOOKAHEAD:
                    o.write(MARK)
                    n, pending = n + 1, -1
            o.write(line)
            if pending >= 0:
                pending += 1
                if s == b"G92 E0":
                    o.write(MARK)
                    n, pending = n + 1, -1
            elif LAYER.match(s):
                pending = 0
    return n


K_ALWAYS = "timelapse.always"


def always(db) -> bool:
    """The global setting: record a timelapse of every print where the printer can (default on)."""
    r = db.one("SELECT value FROM app_state WHERE key=?", (K_ALWAYS,))
    return (r["value"] if r else "1") == "1"


def set_always(db, on: bool) -> None:
    db.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE "
               "SET value=excluded.value, updated_at=now()", (K_ALWAYS, "1" if on else "0"))


def video_path(data_dir: Path, ujid: str) -> Path:
    return data_dir / "timelapses" / f"{ujid}.mp4"


class Renderer:
    """One render at a time, in a background thread; prints.timelapse records rendering | ready | failed: why."""

    def __init__(self, db, up: Uckprint, data_dir: Path, ffmpeg: str | None = None):
        self.db, self.up, self.data_dir, self.ffmpeg = db, up, data_dir, ffmpeg
        self._lock = threading.Lock()

    def _ffmpeg(self) -> str:
        if not self.ffmpeg:
            import imageio_ffmpeg  # the static binary from the wheel
            self.ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        return self.ffmpeg

    def start(self, ujid: str) -> bool:
        """Render in the background if uckprint has frames for this job and no render ran yet."""
        n = self.db.execute("UPDATE prints SET timelapse='rendering' WHERE uckprint_job_id=? AND "
                            "(timelapse IS NULL OR timelapse LIKE 'failed%')", (ujid,))
        if not n:
            return False
        threading.Thread(target=self._run, args=(ujid,), daemon=True).start()
        return True

    def _run(self, ujid: str):
        try:
            with self._lock:
                self.render(ujid)
            self.db.execute("UPDATE prints SET timelapse='ready' WHERE uckprint_job_id=?", (ujid,))
        except Exception as e:  # noqa: BLE001  (recorded, shown, retryable)
            log.warning("timelapse %s: %s", ujid, e)
            self.db.execute("UPDATE prints SET timelapse=? WHERE uckprint_job_id=?", (f"failed: {e}"[:300], ujid))

    def render(self, ujid: str) -> Path:
        r = self.up._req("GET", f"/jobs/{ujid}/timelapse.tar", timeout=300)
        out = video_path(self.data_dir, ujid)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            seq = Path(td)
            with tarfile.open(fileobj=io.BytesIO(r.content)) as t:
                frames = sorted((m for m in t.getmembers() if m.isfile() and m.name.lower().endswith(".jpg")),
                                key=lambda m: m.name)
                if not frames:
                    raise ValueError("uckprint kept no frames")
                for k, m in enumerate(frames, 1):  # renumbered: ffmpeg wants an unbroken sequence
                    (seq / f"{k:05d}.jpg").write_bytes(t.extractfile(m).read())
            tmp = out.with_suffix(".part.mp4")
            p = subprocess.run([self._ffmpeg(), "-loglevel", "error", "-y", "-framerate", "30", "-i", str(seq / "%05d.jpg"),
                                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                "-movflags", "+faststart", str(tmp)], capture_output=True, text=True, timeout=1800)
            if p.returncode:
                raise RuntimeError(f"ffmpeg: {p.stderr.strip()[-200:]}")
            tmp.replace(out)
        try:
            self.up._req("DELETE", f"/jobs/{ujid}/timelapse", timeout=30)
        except UckprintError as e:
            log.info("timelapse %s rendered; uckprint kept its frames: %s", ujid, e.message)
        return out
