"""Model catalog MCP tools: browse models (folders, tags), see their G-code versions and print history, organise them
and record how a print turned out."""
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

from .. import catalog
from ..auth.mcp_scopes import current_principal
from .common import Deps, ann


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except catalog.CatalogError as e:
        raise ToolError(e.message)


def resolve_folder(db, path: str, create: bool) -> int | None:
    """'Brackets/Garage' -> folder id (None for '' or '/'); creates missing folders when create=True."""
    parent = None
    for part in [p.strip() for p in (path or "").split("/") if p.strip()]:
        row = db.one("SELECT id FROM folders WHERE COALESCE(parent_id,0)=? AND lower(name)=lower(?)", (parent or 0, part))
        if row:
            parent = row["id"]
        elif create:
            parent = _call(catalog.create_folder, db, part, parent)["id"]
        else:
            raise ToolError(f"no folder {path!r}")
    return parent


def _brief(m: dict) -> dict:
    return {"id": m["id"], "name": m["name"], "filename": m["filename"], "tags": m["tags"],
            "folder": "/".join(f["name"] for f in m["folder_path"]) or None, "gcode_versions": m["versions"],
            "stats": m["stats"], "notes": m["notes"]}


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="List models", annotations=ann("List catalog models", read_only=True, idempotent=True))
    def list_models(folder: str | None = None, tags: list[str] | None = None, query: str | None = None,
                    include_subfolders: bool = True) -> dict:
        """Browse the model catalog. folder is a path like 'Brackets/Garage' ('' = all, '/unfiled' = models in no
        folder); tags must all match; query searches names, file names, notes and tags. Each model has its tags,
        folder, number of G-code versions and print stats (successes, failures, unjudged). Also returns the folder
        tree and all tags."""
        db = deps.st.db
        unfiled = (folder or "").strip().lower() == "/unfiled"
        fid = None if unfiled or not folder else resolve_folder(db, folder, create=False)
        models = _call(catalog.list_models, db, fid, include_subfolders, unfiled, tags, query, 200)

        def tree(nodes):
            return [{"name": n["name"], "models": n["models"], "children": tree(n["children"])} for n in nodes]
        return {"models": [_brief(m) for m in models], "folders": tree(catalog.folder_tree(db)),
                "tags": catalog.all_tags(db)}

    @mcp.tool(title="Get model", annotations=ann("Get catalog model", read_only=True, idempotent=True))
    def get_model(model_id: int) -> dict:
        """A catalog model with every G-code version (job_id, printer, nozzle, filament, brick layers, derived profile,
        overrides, slicer version, settings hash, G-code stats and per-version print stats) and its print log
        (outcome from the printer, verdict and notes from people). Versions with the same settings_sha256 were sliced
        with identical settings. Slice it again with submit_slice_job(model_id=...)."""
        return _call(catalog.model_detail, deps.st.db, model_id)

    @mcp.tool(title="Organize model",
              annotations=ann("Rename, file, tag or annotate a catalog model", destructive=False, idempotent=True))
    def organize_model(model_id: int, name: str | None = None, folder: str | None = None,
                       tags: list[str] | None = None, notes: str | None = None) -> dict:
        """Change a catalog model's name, folder (a path like 'Brackets/Garage', created if missing; '' = unfiled),
        tags (replaces the whole list) or notes. Only the arguments given change."""
        db = deps.st.db
        fields: dict = {}
        if name is not None:
            fields["name"] = name
        if folder is not None:
            fields["folder_id"] = resolve_folder(db, folder, create=True)
        if tags is not None:
            fields["tags"] = tags
        if notes is not None:
            fields["notes"] = notes
        return _brief(_call(catalog.update_model, db, model_id, fields))

    @mcp.tool(title="Record print result",
              annotations=ann("Record how a print turned out", destructive=False, idempotent=True))
    def record_print_result(print_id: int, verdict: Literal["success", "failure"], notes: str | None = None,
                            pick: float | None = None) -> dict:
        """Record a person's verdict on a logged print (see get_model's prints): success or failure, with notes such
        as 'warped corners' or 'perfect'. For a benchmark print, pick is the value of the best section (one of the
        job's benchmark.sections values, e.g. 215 for the 215 °C block). Only record what the user told you; never
        guess."""
        fields = {"verdict": verdict, **({"notes": notes} if notes is not None else {}),
                  **({"pick": pick} if pick is not None else {})}
        return _call(catalog.judge_print, deps.st.db, print_id, fields, current_principal()[0])
