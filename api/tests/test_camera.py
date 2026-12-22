"""Camera relay: snapshots and the MJPEG stream come from uckprint with the server's token, never the browser's."""
from tests.conftest import FakeUckprint


def test_list_cameras(client, uckprint):
    assert client.get("/api/cameras").json() == FakeUckprint.CAMERAS


def test_snapshot(client, uckprint):
    r = client.get("/api/cameras/ender5-cam/snapshot")
    assert r.status_code == 200 and r.content == FakeUckprint.JPEG
    assert r.headers["content-type"] == "image/jpeg" and r.headers["cache-control"] == "no-store"
    assert r.headers["x-frame-time"] == "2026-12-22T12:00:00Z"
    assert uckprint.router.calls.last.request.headers["authorization"] == "Bearer upk_test"


def test_snapshot_errors(client, uckprint):
    assert client.get("/api/cameras/nope/snapshot").status_code == 404
    assert client.get("/api/cameras/..%2Fprinters/snapshot").status_code == 404  # never builds another uckprint path
    uckprint.camera_down = True
    assert client.get("/api/cameras/ender5-cam/snapshot").status_code == 503


def test_stream_relayed_and_fps_capped(client, uckprint):
    with client.stream("GET", "/api/cameras/ender5-cam/stream?fps=15") as r:
        assert r.status_code == 200
        assert r.headers["content-type"] == "multipart/x-mixed-replace; boundary=frame"
        assert r.headers["cache-control"] == "no-store"
        body = b"".join(r.iter_bytes())
    assert body.count(b"--frame\r\n") == 3 and FakeUckprint.JPEG in body
    up = uckprint.stream_requests[-1]
    assert up.url.params["fps"] == "2.0" and up.headers["authorization"] == "Bearer upk_test"
    client.get("/api/cameras/ender5-cam/stream?fps=0.01").read()
    assert uckprint.stream_requests[-1].url.params["fps"] == "0.2"


def test_stream_errors(client, uckprint):
    assert client.get("/api/cameras/nope/stream").status_code == 404


def test_not_configured(settings, uckprint):
    from fastapi.testclient import TestClient
    from uckslice.main import create_app
    settings.uckprint_token = None
    with TestClient(create_app(settings)) as c:
        assert c.get("/api/cameras/ender5-cam/snapshot").status_code == 503
        assert c.get("/api/cameras/ender5-cam/stream").status_code == 503
