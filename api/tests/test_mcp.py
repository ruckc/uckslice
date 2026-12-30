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
    "list_models": dict(ro=True), "get_model": dict(ro=True), "organize_model": dict(), "record_print_result": dict(),
    "list_benchmarks": dict(ro=True), "run_benchmark": dict(), "calibration_results": dict(ro=True),
    "list_laser_presets": dict(ro=True), "create_laser_job": dict(),
    "check_cnc_file": dict(ro=True), "create_cnc_job": dict(),
    "check_overprint": dict(ro=True), "create_overprint_job": dict(),
}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
PUBLIC_MCP = None  # resource is not checked when loading our own tokens
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def app(settings):
    a = create_app(settings)
    with TestClient(a) as c:
        a.state.c = c
        yield a


def call(app, name, /, scopes=("uckslice.read", "uckslice.slice", "uckslice.print"), **args):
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


def test_mcp_requires_oauth_token(app):
    c, prov = app.state.c, app.state.oauth
    assert c.post("/mcp", json=INIT, headers=HDRS).status_code == 401
    assert c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": "Bearer nope"}).status_code == 401
    assert c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": "Bearer uck_retired"}).status_code == 401
    tok = prov._issue("https://client.example/c.json", "google:1", ["uckslice.read"], "fam-1", PUBLIC_MCP)
    r = c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": f"Bearer {tok.access_token}"})
    assert r.status_code == 200 and "uckslice" in r.text
    app.state.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE family_id='fam-1'")
    assert c.post("/mcp", json=INIT, headers={**HDRS, "Authorization": f"Bearer {tok.access_token}"}).status_code == 401


def test_oauth_tokens_stored_hashed(app, settings):
    import psycopg
    tok = app.state.oauth._issue("https://client.example/c.json", "google:1", ["uckslice.read"], "fam-2", PUBLIC_MCP)
    with psycopg.connect(settings.database_url) as conn:
        dump = " ".join(str(v) for row in conn.execute("select * from oauth_tokens") for v in row)
    assert tok.access_token not in dump and tok.refresh_token not in dump


def test_slice_preview_send_flow(app, uckprint):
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
    with pytest.raises(ToolError, match="not on a printer yet"):
        call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
    out = call(app, "send_job_to_printer", job_id=jid)
    assert out["send_status"] == "sent" and out["printing"] is False and out["held"] is True
    assert out["uckprint_job_id"] == "j_1" and uckprint.jobs["j_1"]["spec"]["hold"] is True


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


def test_status_and_readiness_gate(app, uckprint):
    c = app.state.c
    jid = done_job(app)
    st = call(app, "get_printer_status", printer="ender5")
    assert st["state"] == "idle" and st["connection"] == "connected" and st["temperatures"]["tool0"]["actual"] == 21.0
    assert st["readiness"]["state"] == "needs_reset"
    assert call(app, "list_printers")[0]["readiness"]["state"] == "needs_reset"
    assert call(app, "send_job_to_printer", job_id=jid)["send_status"] == "sent"
    with pytest.raises(ToolError, match="was sent to 'ender5', not 'a350'"):
        call(app, "start_print", printer="a350", job_id=jid, confirm=True)

    # needs_reset (default) -> uckprint refuses, the hint names the operator action
    with pytest.raises(ToolError, match="Refused:.*needs_reset.*clear_bed"):
        call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
    # validation of the human declaration happens here before uckprint is asked
    assert c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "nope", "nozzle": "0.4"}).status_code == 422
    assert c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "pla", "nozzle": "0.9"}).status_code == 422
    # ready but wrong filament -> refused, names the mismatch
    uckprint.readiness["ender5"].update(state="ready", filament="petg", nozzle="0.4")
    with pytest.raises(ToolError, match="Refused:.*needs pla, petg loaded.*change_filament"):
        call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
    assert uckprint.jobs["j_1"]["state"] == "held"
    # the human declares the right setup -> starts; uckprint flips readiness to needs_reset
    r = c.put("/api/printers/ender5/readiness", json={"state": "ready", "filament": "pla", "nozzle": "0.4"}).json()
    assert r["state"] == "ready" and r["filament"] == "pla" and r["available"] is True
    assert call(app, "list_printers")[0]["readiness"]["filament"] == "pla"
    out = call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
    assert out["started"] and out["uckprint_job_id"] == "j_1" and uckprint.jobs["j_1"]["state"] == "printing"
    assert c.get("/api/printers/ender5/readiness").json()["state"] == "needs_reset"
    with pytest.raises(ToolError, match="the job is printing"):  # uckprint: only held/queued jobs change
        call(app, "start_print", printer="ender5", job_id=jid, confirm=True)
    # the uckprint job vanished (e.g. cancelled and purged) -> tell the model to send again
    uckprint.jobs.clear()
    with pytest.raises(ToolError, match="send it again"):
        call(app, "start_print", printer="ender5", job_id=jid, confirm=True)


def test_readiness_when_uckprint_is_down(app, uckprint):
    uckprint.router.routes.clear()
    uckprint.router.route().mock(side_effect=httpx.ConnectError("down"))
    r = app.state.c.get("/api/printers/ender5/readiness").json()
    assert r["state"] == "needs_reset" and r["available"] is False and "unreachable" in r["reason"]
    assert app.state.c.put("/api/printers/ender5/readiness",
                           json={"state": "ready", "filament": "pla", "nozzle": "0.4"}).status_code == 502
    with pytest.raises(ToolError, match="unreachable"):
        call(app, "get_printer_status", printer="ender5")


def test_operator_request(app, uckprint):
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


def test_upload_model_organizes(app):
    b = lambda x: base64.b64encode(x).decode()
    up = call(app, "upload_model", model_base64=b(b"solid clip"), model_filename="clip.stl", folder="Garage/Clips",
              tags=["Garage", "clip"], notes="PETG", name="Cable clip")
    assert up["already_catalogued"] is False and up["folder"] == "Garage/Clips" and up["catalog_name"] == "Cable clip"
    assert up["tags"] == ["clip", "garage"] and up["kind"] == "mesh"
    assert call(app, "get_model", model_id=up["model_id"])["notes"] == "PETG"
    # same folder path again reuses it (case-insensitive), same bytes move the existing model
    again = call(app, "upload_model", model_base64=b(b"solid clip"), model_filename="c.stl", folder="garage/clips/Old")
    assert again["model_id"] == up["model_id"] and again["already_catalogued"] and again["folder"] == "Garage/Clips/Old"
    assert again["catalog_name"] == "Cable clip" and again["tags"] == ["clip", "garage"]
    tree = call(app, "list_models")["folders"]
    assert [f["name"] for f in tree] == ["Garage"] and [f["name"] for f in tree[0]["children"]] == ["Clips"]
    plain = call(app, "upload_model", model_base64=b(b"solid x2"), model_filename="x2.stl")
    assert plain["folder"] is None and plain["tags"] == []
    from uckslice import calibration
    calibration.calibration_folder(app.state.db)
    n = len(call(app, "list_models")["models"])
    with pytest.raises(ToolError, match="Calibration folder is managed by uckslice"):
        call(app, "upload_model", model_base64=b(b"solid y"), model_filename="y.stl", folder="Calibration")
    with pytest.raises(ToolError, match="Calibration folder is managed by uckslice"):
        call(app, "upload_model", model_base64=b(b"solid y"), model_filename="y.stl", folder="Calibration/Mine")
    assert len(call(app, "list_models")["models"]) == n  # nothing stored


def test_catalog_tools(app, uckprint):
    up = call(app, "upload_model", model_base64=base64.b64encode(b"solid hook").decode(), model_filename="hook.stl")
    mid = up["model_id"]
    assert up["already_catalogued"] is False and up["catalog_name"] == "hook"
    again = call(app, "upload_model", model_base64=base64.b64encode(b"solid hook").decode(), model_filename="h2.stl")
    assert again["model_id"] == mid and again["already_catalogued"] is True
    out = call(app, "organize_model", model_id=mid, folder="Garage/Hooks", tags=["Wall", "hook"], notes="M4 screws")
    assert out["folder"] == "Garage/Hooks" and out["tags"] == ["hook", "wall"]
    listing = call(app, "list_models", folder="Garage")
    assert [m["id"] for m in listing["models"]] == [mid] and listing["folders"][0]["name"] == "Garage"
    assert call(app, "list_models", folder="Garage", include_subfolders=False)["models"] == []
    assert call(app, "list_models", tags=["wall"])["models"][0]["id"] == mid
    assert call(app, "list_models", folder="/unfiled")["models"] == []
    with pytest.raises(ToolError, match="no folder"):
        call(app, "list_models", folder="Nope")
    job = call(app, "submit_slice_job", printer="ender5", nozzle="0.4", filament="pla", brick_layers=False,
               model_id=mid)
    for _ in range(100):
        if call(app, "get_job", job_id=job["id"])["status"] == "done":
            break
        time.sleep(0.1)
    m = call(app, "get_model", model_id=mid)
    assert m["gcode_versions"][0]["job_id"] == job["id"] and m["gcode_versions"][0]["slicer_version"]
    app.state.watcher.handle("job.state", {"job_id": "u_1", "printer": "ender5", "from": "printing",
                                           "to": "completed", "source_ref": f"uckslice:{job['id']}"})
    pid = call(app, "get_model", model_id=mid)["prints"][0]["id"]
    r = call(app, "record_print_result", print_id=pid, verdict="failure", notes="warped corners")
    assert r["verdict"] == "failure" and r["notes"] == "warped corners"
    assert call(app, "get_model", model_id=mid)["stats"]["failures"] == 1
    with pytest.raises(ToolError, match="insufficient|scope"):
        call(app, "record_print_result", scopes=("uckslice.read",), print_id=pid, verdict="success")
