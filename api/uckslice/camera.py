"""Printer cameras, relayed from uckprint so they stay behind uckslice's login and the uckprint token never reaches
the browser. Snapshots are single JPEGs; the live view is uckprint's MJPEG stream passed through unbuffered, with the
frame rate capped for viewers over the internet. See docs/uckprint.md."""
import re

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from .uckprint import NotConfigured, UckprintError

router = APIRouter(tags=["cameras"])
CAMERA_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_FPS = 2.0  # ~600 KB/s at 1280x720; plenty to watch a print
NO_STORE = {"Cache-Control": "no-store"}


def _http_error(e: UckprintError) -> HTTPException:
    if isinstance(e, NotConfigured):
        return HTTPException(503, "uckprint is not configured")
    if e.status in (404, 503):
        return HTTPException(e.status, "camera not found" if e.status == 404 else "camera unavailable")
    return HTTPException(502, "uckprint unreachable" if e.status == 0 else f"uckprint error {e.status}")


def _check(cid: str):
    if not CAMERA_ID.match(cid):
        raise HTTPException(404, "camera not found")


@router.get("/api/cameras")
def cameras(request: Request):
    try:
        return request.app.state.uckprint.cameras(timeout=5)
    except UckprintError as e:
        raise _http_error(e)


@router.get("/api/cameras/{cid}/snapshot")
def snapshot(cid: str, request: Request):
    _check(cid)
    try:
        r = request.app.state.uckprint.snapshot(cid)
    except UckprintError as e:
        raise _http_error(e)
    headers = dict(NO_STORE)
    if t := r.headers.get("X-Frame-Time"):
        headers["X-Frame-Time"] = t
    return Response(r.content, media_type="image/jpeg", headers=headers)


@router.get("/api/cameras/{cid}/stream")
async def stream(cid: str, request: Request, fps: float = 1.0):
    _check(cid)
    up = request.app.state.uckprint
    if not up.configured:
        raise _http_error(NotConfigured())
    fps = min(max(fps, 0.2), MAX_FPS)
    client = httpx.AsyncClient(timeout=httpx.Timeout(10, read=60))
    try:
        req = client.build_request("GET", f"{up.base}/cameras/{cid}/stream", params={"fps": fps},
                                   headers=up._headers())
        r = await client.send(req, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "uckprint unreachable")
    if r.status_code >= 300:
        await r.aclose()
        await client.aclose()
        raise _http_error(UckprintError("camera stream", r.status_code))

    async def body():
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        except httpx.HTTPError:
            return  # upstream ended; the browser shows the last frame
        finally:
            await r.aclose()
            await client.aclose()

    ctype = r.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame")
    return StreamingResponse(body(), media_type=ctype, headers={**NO_STORE, "X-Accel-Buffering": "no"})
