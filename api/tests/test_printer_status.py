import httpx

PRINTING = {
    "id": "ender5", "name": "Creality Ender 5", "connection": "connected", "state": "printing", "error": None,
    "heaters": {"tool0": {"actual": 205.0, "target": 210.0}, "bed": {"actual": 60.0, "target": 60.0}},
    "readiness": {"state": "needs_reset"}, "queue": {"paused": False, "length": 1, "blocked_reason": "printer_busy"},
    "current_job": {"id": "j_9", "name": "cube", "state": "printing", "file": {"name": "cube.gcode"},
                    "source": {"system": "uckslice", "ref": "12"},
                    "progress": {"percent": 42.0, "elapsed_s": 300, "remaining_s": 600, "layer": 7, "z_mm": 1.6}},
    "camera_ids": ["ender5-cam"]}


def test_unknown_printer(client):
    assert client.get("/api/printers/nope/status").status_code == 404


def test_status_ok(client, uckprint):
    uckprint.printer_override = httpx.Response(200, json=PRINTING)
    r = client.get("/api/printers/ender5/status").json()
    assert uckprint.router.calls.last.request.headers["authorization"] == "Bearer upk_test"
    assert r["available"] is True and r["state"] == "printing" and r["connection"] == "connected"
    assert r["temperatures"]["bed"]["target"] == 60.0
    assert r["progress"] == {"percent": 42.0, "print_time_s": 300, "time_left_s": 600, "layer": 7, "z_mm": 1.6}
    assert r["current_job"] == {"file": "cube.gcode", "uckprint_job_id": "j_9", "state": "printing",
                                "uckslice_job_id": "12", "filament_swap": None}
    assert r["camera_ids"] == ["ender5-cam"] and r["queue"]["length"] == 1


def test_released_printer(client, uckprint):
    uckprint.printer_override = httpx.Response(
        200, json={**PRINTING, "connection": "released", "state": "offline", "current_job": None})
    r = client.get("/api/printers/ender5/status").json()
    assert r["available"] is True and r["connection"] == "released" and r["current_job"]["file"] is None


def test_unreachable(client, uckprint):
    uckprint.printer_override = httpx.ConnectError("boom")
    r = client.get("/api/printers/ender5/status")
    assert r.status_code == 200
    assert r.json()["available"] is False and r.json()["reason"] == "unreachable"


def test_uckprint_error_status(client, uckprint):
    uckprint.printer_override = httpx.Response(
        403, json={"title": "Forbidden", "status": 403, "detail": "token lacks printers:read", "code": "forbidden"})
    r = client.get("/api/printers/ender5/status").json()
    assert r["available"] is False and r["reason"] == "error" and "403" in r["message"]
    assert "printers:read" in r["message"]
