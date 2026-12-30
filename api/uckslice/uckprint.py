"""Client for uckprint, the print server on the Pi that owns the printers (serial ports, queue, readiness, cameras).

uckslice talks to printers only through uckprint's API v1 (https://github.com/ruckc/uckprint, docs/api.md):
`UCKSLICE_UCKPRINT_URL` (e.g. http://192.168.23.78/print/api/v1) and a bearer token `UCKSLICE_UCKPRINT_TOKEN`
(scopes printers:read camera:read jobs:write printers:operate printers:control). Writes carry `X-Uckprint-Actor`
(the signed-in user or MCP client) for uckprint's audit trail.

uckprint owns the start gate: a queued job starts only when a human has marked the printer ready and the declared
filament and nozzle match the job. uckslice submits jobs with `hold=true` (upload, never auto-start) and releases a
held job with `require_ready=true` when a print is explicitly started."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import httpx

log = logging.getLogger("uckslice.uckprint")


class UckprintError(Exception):
    """A failed call. `status` is the HTTP status (0 when unreachable); `code` and `blocked_reason` come from
    uckprint's RFC 9457 problem body when present."""

    def __init__(self, message: str, status: int = 0, code: str | None = None, blocked_reason: str | None = None):
        super().__init__(message)
        self.message, self.status, self.code, self.blocked_reason = message, status, code, blocked_reason


class NotConfigured(UckprintError):
    def __init__(self):
        super().__init__("uckprint is not configured (UCKSLICE_UCKPRINT_URL / UCKSLICE_UCKPRINT_TOKEN)", 0,
                         "not_configured")


def _problem(r: httpx.Response, what: str) -> UckprintError:
    code = blocked = None
    detail = r.text[:300]
    try:
        body = r.json()
        code, blocked = body.get("code"), body.get("blocked_reason")
        detail = body.get("detail") or body.get("title") or detail
    except ValueError:
        pass
    return UckprintError(f"uckprint {what} returned {r.status_code}: {detail}", r.status_code, code, blocked)


class Uckprint:
    def __init__(self, base_url: str | None, token: str | None, timeout: float = 30,
                 transport: httpx.BaseTransport | None = None):
        self.base = (base_url or "").rstrip("/")
        self.token = token or ""
        self.timeout = timeout
        self.transport = transport  # tests

    @property
    def configured(self) -> bool:
        return bool(self.base and self.token)

    def _headers(self, actor: str | None = None, extra: dict | None = None) -> dict:
        h = {"Authorization": f"Bearer {self.token}"}
        if actor:
            h["X-Uckprint-Actor"] = actor
        if extra:
            h.update(extra)
        return h

    def _client(self, timeout: float | None = None) -> httpx.Client:
        return httpx.Client(timeout=timeout or self.timeout, transport=self.transport)

    def _req(self, method: str, path: str, *, actor: str | None = None, timeout: float | None = None,
             headers: dict | None = None, **kw) -> httpx.Response:
        if not self.configured:
            raise NotConfigured()
        try:
            with self._client(timeout) as c:
                r = c.request(method, self.base + path, headers=self._headers(actor, headers), **kw)
        except httpx.HTTPError as e:
            raise UckprintError(f"uckprint unreachable: {e}")
        if r.status_code >= 300:
            raise _problem(r, f"{method} {path}")
        return r

    def _json(self, method: str, path: str, **kw):
        r = self._req(method, path, **kw)
        return r.json() if r.content else {}

    # --- printers -----------------------------------------------------------------------------
    def printers(self, timeout: float | None = None) -> list[dict]:
        return self._json("GET", "/printers", timeout=timeout)

    def printer(self, pid: str, timeout: float | None = None) -> dict:
        return self._json("GET", f"/printers/{pid}", timeout=timeout)

    def readiness(self, pid: str) -> dict:
        return self._json("GET", f"/printers/{pid}/readiness")

    def set_readiness(self, pid: str, body: dict, actor: str | None = None) -> dict:
        return self._json("PUT", f"/printers/{pid}/readiness", json=body, actor=actor)

    # --- cameras -------------------------------------------------------------------------------
    def cameras(self, timeout: float | None = None) -> list[dict]:
        return (self._json("GET", "/cameras", timeout=timeout) or {}).get("cameras") or []

    def snapshot(self, cid: str) -> httpx.Response:
        """GET /cameras/{id}/snapshot: one JPEG (uckprint waits up to 5 s for a fresh frame)."""
        return self._req("GET", f"/cameras/{cid}/snapshot", timeout=10)

    # --- firmware -----------------------------------------------------------------------------
    def firmware(self, timeout: float | None = None) -> list[dict]:
        """GET /firmware: images uckprint built (name, description, klipper_version, sha256, size_bytes)."""
        return (self._json("GET", "/firmware", timeout=timeout) or {}).get("firmware") or []

    def firmware_file(self, name: str, file: str) -> httpx.Response:
        """GET /firmware/{name}/{file}: firmware.bin (with X-Sha256) or firmware.config."""
        return self._req("GET", f"/firmware/{name}/{file}", timeout=60)

    # --- jobs ---------------------------------------------------------------------------------
    def submit_job(self, path: Path, filename: str, job: dict, idempotency_key: str, actor: str | None = None,
                   timeout: float = 300) -> dict:
        """POST /jobs (multipart `job` JSON + `file`). A repeated Idempotency-Key returns the existing job."""
        with open(path, "rb") as f:
            files = {"job": (None, json.dumps(job), "application/json"),
                     "file": (filename, f, "application/octet-stream")}
            return self._json("POST", "/jobs", files=files, actor=actor, timeout=timeout,
                              headers={"Idempotency-Key": idempotency_key})

    def job(self, job_id: str) -> dict:
        return self._json("GET", f"/jobs/{job_id}")

    def jobs_since(self, source_system: str, updated_since: str | None, max_pages: int = 50) -> list[dict]:
        """All jobs from `source_system` updated since the time given (GET /jobs, following next_cursor)."""
        out, cursor = [], None
        for _ in range(max_pages):
            params = {"source_system": source_system, "limit": 200}
            if updated_since:
                params["updated_since"] = updated_since
            if cursor:
                params["cursor"] = cursor
            page = self._json("GET", "/jobs", params=params)
            out += page.get("jobs") or []
            if not (cursor := page.get("next_cursor")):
                break
        return out

    def patch_job(self, job_id: str, body: dict, actor: str | None = None) -> dict:
        return self._json("PATCH", f"/jobs/{job_id}", json=body, actor=actor)

    def jobs_on(self, printer: str, state: str) -> list[dict]:
        """Jobs on one printer in one state (GET /jobs?printer=&state=), first page of 200."""
        return self._json("GET", "/jobs", params={"printer": printer, "state": state, "limit": 200}).get("jobs") or []

    def reprint(self, job_id: str, body: dict, actor: str | None = None) -> dict:
        """A new job from an ended one's stored file (no re-upload)."""
        return self._json("POST", f"/jobs/{job_id}/reprint", json=body, actor=actor)

    def printer_action(self, pid: str, body: dict, actor: str | None = None) -> dict:
        """home, move, extrude, fan, motors_off, set_temperature, cooldown, emergency_stop, connect (202: queued)."""
        return self._json("POST", f"/printers/{pid}/actions", json=body, actor=actor)

    def send_gcode(self, pid: str, body: dict, actor: str | None = None) -> dict:
        return self._json("POST", f"/printers/{pid}/gcode", json=body, actor=actor)

    def queue_op(self, pid: str, op: str, actor: str | None = None) -> dict:
        return self._json("POST", f"/printers/{pid}/queue/{op}", actor=actor)

    def job_action(self, job_id: str, body: dict, actor: str | None = None) -> dict:
        return self._json("POST", f"/jobs/{job_id}/actions", json=body, actor=actor)

    # --- events -------------------------------------------------------------------------------
    def events(self, last_event_id: str | None = None, stop=None) -> Iterator[tuple[str | None, str, dict]]:
        """Yield (id, event, data) from GET /events until the stream ends or `stop()` is true. Raises UckprintError
        when the stream cannot be opened; returns normally when it closes (the caller reconnects)."""
        if not self.configured:
            raise NotConfigured()
        h = self._headers(extra={"Accept": "text/event-stream"})
        if last_event_id:
            h["Last-Event-ID"] = last_event_id
        # no read timeout beyond the 15 s ping interval with margin; connect fails fast
        timeout = httpx.Timeout(10, read=60)
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as c, \
                    c.stream("GET", self.base + "/events", headers=h) as r:
                if r.status_code >= 300:
                    r.read()
                    raise _problem(r, "GET /events")
                eid, ev, data = None, "message", []
                for line in r.iter_lines():
                    if stop and stop():
                        return
                    if line == "":
                        if data:
                            try:
                                payload = json.loads("\n".join(data))
                            except ValueError:
                                payload = {"raw": "\n".join(data)}
                            yield eid, ev, payload
                        elif ev == "resync":
                            yield eid, ev, {}
                        ev, data = "message", []
                        continue
                    if line.startswith(":"):
                        continue  # ping comment
                    field, _, value = line.partition(":")
                    value = value[1:] if value.startswith(" ") else value
                    if field == "id":
                        eid = value
                    elif field == "event":
                        ev = value
                    elif field == "data":
                        data.append(value)
        except httpx.HTTPError as e:
            raise UckprintError(f"uckprint event stream failed: {e}")


def status_view(pid: str, p: dict) -> dict:
    """uckprint Printer -> the operator UI's status shape (available=True)."""
    heaters = p.get("heaters") or {}
    cj = p.get("current_job") or {}
    prog = cj.get("progress") or {}
    src = cj.get("source") or {}
    return {
        "printer": pid, "available": True,
        "connection": p.get("connection"), "state": p.get("state"), "error": p.get("error"),
        "temperatures": {k: {"actual": v.get("actual"), "target": v.get("target")} for k, v in heaters.items()},
        "current_job": {"file": (cj.get("file") or {}).get("name") or cj.get("name"), "uckprint_job_id": cj.get("id"),
                        "state": cj.get("state"),
                        # waiting at an overprint colour swap (uckprint >= 0.7): {color, index, count}, else null
                        "filament_swap": cj.get("filament_swap"),
                        "uckslice_job_id": src.get("ref") if src.get("system") == "uckslice" else None},
        "progress": {"percent": prog.get("percent"), "print_time_s": prog.get("elapsed_s"),
                     "time_left_s": prog.get("remaining_s"), "layer": prog.get("layer"), "z_mm": prog.get("z_mm")},
        "queue": p.get("queue") or {},
        "camera_ids": p.get("camera_ids") or [],
        # laser-capable printers: the mounted toolhead {tool, name, laser_w, output_on, focus_height_mm} and the
        # enclosure {door_open}, as uckprint detects them (null until the printer is connected)
        "toolhead": p.get("toolhead"), "enclosure": p.get("enclosure"),
        # the camera light: shown only when the firmware has one; {on, brightness, color}
        "light_supported": ((p.get("firmware") or {}).get("capabilities") or {}).get("light") is True,
        "light": p.get("light"),
        "timelapse_supported": ((p.get("firmware") or {}).get("capabilities") or {}).get("timelapse_macro") is True,
    }


def unavailable(pid: str, e: UckprintError) -> dict:
    reason = "not_configured" if isinstance(e, NotConfigured) else "unreachable" if e.status == 0 else "error"
    return {"printer": pid, "available": False, "reason": reason, "message": e.message}
