"""Printer firmware, relayed from uckprint (GET /firmware, /firmware/{name}/firmware.bin|firmware.config) so the
downloads sit behind uckslice's login next to everything else about the printers. uckprint builds the images (e.g. the
Ender 5's Klipper MCU firmware) and reports a SHA-256 for each; uckslice passes them through unchanged. See
docs/uckprint.md."""
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .uckprint import NotConfigured, UckprintError

router = APIRouter(tags=["firmware"])
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
FILES = {"firmware.bin": "application/octet-stream", "firmware.config": "text/plain; charset=utf-8"}


def _http_error(e: UckprintError) -> HTTPException:
    if isinstance(e, NotConfigured):
        return HTTPException(503, "uckprint is not configured")
    if e.status == 404:
        return HTTPException(404, "firmware not found")
    return HTTPException(502, "uckprint unreachable" if e.status == 0 else f"uckprint error {e.status}")


def _printer_for(name: str, printers: dict) -> str | None:
    """uckprint names an image after the printer and its board (ender5-skr-mini-e3-v3)."""
    return next((pid for pid in sorted(printers, key=len, reverse=True) if name == pid or name.startswith(pid + "-")),
                None)


@router.get("/api/firmware")
def list_firmware(request: Request):
    try:
        items = request.app.state.uckprint.firmware(timeout=5)
    except UckprintError as e:
        raise _http_error(e)
    printers = request.app.state.printers
    out = []
    for f in items:
        name = str(f.get("name", ""))
        if not NAME.match(name):
            continue
        out.append({"name": name, "description": f.get("description") or "",
                    "klipper_version": f.get("klipper_version"), "sha256": f.get("sha256"),
                    "size_bytes": f.get("size_bytes"), "printer": _printer_for(name, printers),
                    "download_url": f"/api/firmware/{name}/firmware.bin",
                    "config_url": f"/api/firmware/{name}/firmware.config"})
    return out


@router.get("/api/firmware/{name}/{file}")
def firmware_file(name: str, file: str, request: Request):
    if not NAME.match(name) or file not in FILES:
        raise HTTPException(404, "firmware not found")
    try:
        r = request.app.state.uckprint.firmware_file(name, file)
    except UckprintError as e:
        raise _http_error(e)
    # The SD card file must be named firmware.bin; the hash lets the user check the copy before flashing.
    headers = {"Content-Disposition": f'attachment; filename="{file}"', "Cache-Control": "no-store"}
    if (sha := r.headers.get("x-sha256")) and file == "firmware.bin":
        headers["X-Sha256"] = sha
    return Response(r.content, media_type=FILES[file], headers=headers)
