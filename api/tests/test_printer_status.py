import httpx
import respx

PRINTER = {"state": {"text": "Printing", "flags": {"operational": True, "printing": True}},
           "temperature": {"tool0": {"actual": 205.0, "target": 210.0}, "bed": {"actual": 60.0, "target": 60.0}}}
JOB = {"job": {"file": {"name": "cube.gcode"}, "estimatedPrintTime": 900},
       "progress": {"completion": 42.0, "printTime": 300, "printTimeLeft": 600}, "state": "Printing"}


def test_unknown_printer(client):
    assert client.get("/api/printers/nope/status").status_code == 404


def test_no_api_key(client):
    r = client.get("/api/printers/ender5/status").json()
    assert r["available"] is False and r["reason"] == "no_api_key" and "API key" in r["message"]


def test_status_ok(client):
    client.put("/api/printers/ender5", json={"api_key": "K"})
    with respx.mock:
        respx.get("http://ender5/api/printer").mock(return_value=httpx.Response(200, json=PRINTER))
        respx.get("http://ender5/api/job").mock(return_value=httpx.Response(200, json=JOB))
        r = client.get("/api/printers/ender5/status").json()
    assert r["available"] is True and r["state"] == "Printing"
    assert r["temperatures"]["bed"]["target"] == 60.0
    assert r["progress"]["percent"] == 42.0 and r["progress"]["time_left_s"] == 600
    assert r["current_job"]["file"] == "cube.gcode"


def test_unreachable(client):
    client.put("/api/printers/ender5", json={"api_key": "K"})
    with respx.mock:
        respx.get("http://ender5/api/printer").mock(side_effect=httpx.ConnectError("boom"))
        r = client.get("/api/printers/ender5/status")
    assert r.status_code == 200
    assert r.json()["available"] is False and r.json()["reason"] == "unreachable"


def test_octoprint_error_status(client):
    client.put("/api/printers/ender5", json={"api_key": "K"})
    with respx.mock:
        respx.get("http://ender5/api/printer").mock(return_value=httpx.Response(403, text="forbidden"))
        r = client.get("/api/printers/ender5/status").json()
    assert r["available"] is False and "403" in r["message"]
