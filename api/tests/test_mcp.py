import asyncio
import json
import base64
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from uckslice.main import create_app

EXPECTED = {
    "list_printers": dict(ro=True), "list_profiles": dict(ro=True), "upload_model": dict(),
    "submit_slice_job": dict(), "get_job": dict(ro=True), "list_jobs": dict(ro=True),
    "get_gcode_preview": dict(ro=True), "send_job_to_printer": dict(ow=True),
    "start_print": dict(destructive=True, ow=True, confirm=True), "get_printer_status": dict(ro=True, ow=True),
    "request_operator_action": dict(ow=True),
}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def app(settings):
    a = create_app(settings)
    with TestClient(a) as c:
        a.state.c = c
        yield a


def call(app, name, scopes=("uckslice.read", "uckslice.slice", "uckslice.print"), **args):
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    async def run():
        auth_context_var.set(AuthenticatedUser(AccessToken(token="t", client_id="test", scopes=list(scopes))))
        return await app.state.mcp.call_tool(name, args)
    r = asyncio.run(run())
    sc = getattr(r, "structured_content", None)
    if sc is None:
        sc = json.loads(r.content[0].text)
    return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc


def test_all_tools_annotated(app):
    tools = asyncio.run(app.state.mcp.list_tools())
    assert {t.name for t in tools} == set(EXPECTED)  # exactly the agreed tool set
    for t in tools:
        a, e = t.annotations, EXPECTED[t.name]
        assert a and a.title, t.name
        for hint in ("read_only_hint", "destructive_hint", "idempotent_hint", "open_world_hint"):
            assert getattr(a, hint) is not None, (t.name, hint)
        assert a.read_only_hint == e.get("ro", False), t.name
        assert a.destructive_hint == e.get("destructive", False), t.name
        assert a.open_world_hint == e.get("ow", False), t.name
        assert ("confirm" in t.input_schema["properties"]) == e.get("confirm", False), t.name


def test_start_print_requires_confirm(app):
    with respx.mock:
        with pytest.raises(ToolError, match="confirm=true"):
            call(app, "start_print", printer="ender5", job_id=1, confirm=False)


def test_mcp_requires_bearer(app):
    c = app.state.c
    assert c.post("/mcp", json=INIT, headers=HDRS).status_code == 401
    assert c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": "Bearer nope"}).status_code == 401
    secret = c.post("/api/tokens", json={"name": "t"}).json()["token"]
    r = c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": f"Bearer {secret}"})
    assert r.status_code == 200 and "uckslice" in r.text
    tid = c.get("/api/tokens").json()[0]["id"]
    assert c.delete(f"/api/tokens/{tid}").status_code == 204
    assert c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": f"Bearer {secret}"}).status_code == 401


def test_tokens_stored_hashed(app, settings):
    import psycopg
    secret = app.state.c.post("/api/tokens", json={"name": "x"}).json()["token"]
    listing = app.state.c.get("/api/tokens")
    assert secret not in listing.text and "token_hash" not in listing.text
    with psycopg.connect(settings.database_url) as conn:
        dump = " ".join(str(v) for row in conn.execute("select * from api_tokens") for v in row)
    assert secret not in dump


def test_slice_preview_send_flow(app):
    ref = call(app, "upload_model", model_base64=base64.b64encode(b"solid x").decode(), model_filename="cube.stl")
    assert ref["model_ref"] == "cube.stl"
    job = call(app, "submit_slice_job", printer="ender5", nozzle="0.4", filament="pla", brick_layers=True,
               model_ref="cube.stl")
    jid = job["id"]
    for _ in range(100):
        j = call(app, "get_job", job_id=jid)
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert j["status"] == "done" and j["brick_layers"] is True
    assert call(app, "list_jobs")
    prev = call(app, "get_gcode_preview", job_id=jid)
    assert prev["gcode_url"] == f"/api/jobs/{jid}/gcode" and prev["size_bytes"] > 0
    # no API key yet
    with pytest.raises(ToolError, match="API key"):
        call(app, "send_job_to_printer", job_id=jid)
    app.state.c.put("/api/printers/ender5", json={"api_key": "K"})
    with respx.mock:
        up = respx.post("http://ender5/api/files/local").mock(return_value=httpx.Response(201, json={}))
        out = call(app, "send_job_to_printer", job_id=jid)
        assert out["send_status"] == "sent" and out["printing"] is False and b'name="print"' in up.calls.last.request.content
        assert b"false" in up.calls.last.request.content


def test_model_ref_path_traversal(app):
    with pytest.raises(ToolError, match="not found"):
        call(app, "submit_slice_job", printer="ender5", nozzle="0.4", filament="pla", brick_layers=False,
             model_ref="../uckslice.db")


def done_job(app):
    call(app, "upload_model", model_base64=base64.b64encode(b"solid x").decode(), model_filename="cube.stl")
    jid = call(app, "submit_slice_job", printer="ender5", nozzle="0.4", filament="pla", brick_layers=False,
               model_ref="cube.stl")["id"]
    for _ in range(100):
        if call(app, "get_job", job_id=jid)["status"] == "done":
            return jid
        time.sleep(0.1)
    raise AssertionError("slice did not finish")


PRINTER = {"state": {"text": "Operational", "flags": {"operational": True, "printing": False}},
           "temperature": {"tool0": {"actual": 21.0, "target": 0.0}, "bed": {"actual": 20.0, "target": 0.0}}}


def test_status_and_readiness_gate(app):
    c = app.state.c
    c.put("/api/printers/ender5", json={"api_key": "K"})
    jid = done_job(app)
    with respx.mock:
        respx.get("http://ender5/api/printer").mock(return_value=httpx.Response(200, json=PRINTER))
        respx.get("http://ender5/api/job").mock(return_value=httpx.Response(200, json={
            "job": {"file": {"name": "cube.gcode"}}, "progress": {"completion": None}, "state": "Operational"}))
        sel = respx.post("http://ender5/api/files/local/cube.gcode").mock(return_value=httpx.Response(204))
        start = respx.post("http://ender5/api/job").mock(return_value=httpx.Response(204))
        st = call(app, "get_printer_status", printer="ender5")
        assert st["state"] == "Operational" and st["temperatures"]["tool0"]["actual"] == 21.0
        assert st["readiness"]["state"] == "needs_reset"
        assert call(app, "list_printers")[0]["readiness"]["state"] == "needs_reset"

        # needs_reset (default) -> refused
        with pytest.raises(ToolError, match="needs_reset"):
            call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
        # validation of the human declaration
        assert c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "nope", "nozzle": "0.4"}).status_code == 422
        # ready but wrong filament / nozzle -> refused, names the mismatch
        assert c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "pla", "nozzle": "0.4"}).json()["state"] == "ready"
        from uckslice import readiness
        readiness.mark_ready("ender5", "petg", "0.6")
        with pytest.raises(ToolError, match="filament.*'pla'.*'petg'.*nozzle.*'0.4'.*'0.6'"):
            call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
        assert not start.called
        # matching -> starts, flips to needs_reset
        readiness.mark_ready("ender5", "pla", "0.4")
        assert call(app, "list_printers")[0]["readiness"]["filament"] == "pla"
        assert call(app, "start_print", printer="ender5", job_id=jid, confirm=True)["started"]
        assert sel.called and start.called
        assert c.get("/api/printers/ender5/readiness").json()["state"] == "needs_reset"
        with pytest.raises(ToolError, match="needs_reset"):
            call(app, "start_print", printer="ender5", job_id=jid, confirm=True)


def test_operator_request(app):
    from uckslice import notify
    seen = []

    class Fake:
        def notify(self, event, title, body, url, tag):
            seen.append((event, title, body))

    prev = notify._service
    notify.set_service(Fake())
    try:
        r = call(app, "request_operator_action", printer="ender5", action="clear_bed", message="clear the bed, load PETG")
    finally:
        notify.set_service(prev)
    assert r["status"] == "open" and seen[0][0] == "operator_action_requested"
    assert "clear bed" in seen[0][1] and seen[0][2] == "clear the bed, load PETG"
    reqs = app.state.c.get("/api/operator-requests").json()
    assert reqs[0]["message"] == "clear the bed, load PETG"
    with pytest.raises(ToolError):
        call(app, "request_operator_action", printer="ender5", action="explode", message="x")
    app.state.c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "pla", "nozzle": "0.4"})
    assert app.state.c.get("/api/operator-requests").json() == []  # marking ready resolves open requests


def test_print_end_marks_needs_reset(app):
    """Merge wiring: the OctoPrint watcher's print-end callback must dirty the printer."""
    from uckslice import readiness
    readiness.mark_ready("ender5", "pla", "0.4")
    assert readiness.get_readiness("ender5")["state"] == "ready"
    app.state.watcher._print_ended("ender5", "finished")
    assert readiness.get_readiness("ender5")["state"] == "needs_reset"
