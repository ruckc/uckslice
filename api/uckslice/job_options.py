"""Per-job overrides and derived-profile selection for POST /api/jobs (issues #22, #23)."""
import json

from fastapi import HTTPException, Request

from .derived import COMBO, DerivedError, chain_overrides, effective_combo, get_store
from .settings_api import OverrideError, catalog_of, http_error, normalize, validate_for

JSON_COLS = ("overrides", "effective_overrides", "gcode_meta", "benchmark", "laser", "cnc", "overprint")


def prepare(request: Request, printer: str, nozzle: str, filament: str, brick: bool,
            overrides_json: str | None, derived_profile: str | None) -> dict:
    """Validate and merge: derived chain < job overrides. Returns the columns to record on the job."""
    cat = catalog_of(request)
    try:
        raw = json.loads(overrides_json) if overrides_json else {}
    except json.JSONDecodeError as e:
        raise HTTPException(422, {"message": f"overrides is not valid JSON: {e}", "errors": [str(e)]})
    try:
        job_ov = normalize(cat, raw)
        merged, derived = {}, derived_profile or None
        if derived:
            store = get_store(request)
            if not store.exists(derived):
                raise HTTPException(422, {"message": f"unknown derived profile {derived!r}", "errors": ["unknown derived profile"]})
            chain_ids, dnorm, dbrick = chain_overrides(store, derived)
            try:
                combo = effective_combo(store.chain(derived))
            except DerivedError as e:
                raise HTTPException(e.status, {"message": str(e), "errors": e.errors})
            for k, v in zip(COMBO, (printer, nozzle, filament)):
                if combo[k] and combo[k] != v:
                    raise HTTPException(422, {"message": f"derived profile {derived!r} requires {k} {combo[k]!r}, not {v!r}",
                                              "errors": [f"{k} mismatch"]})
            merged.update(dnorm)
            brick = brick or dbrick
        merged.update(job_ov)
        if merged:
            validate_for(request.app.state, cat, merged, (printer, nozzle, filament), brick)
    except OverrideError as e:
        raise http_error(e)
    return {"brick": brick, "overrides": job_ov, "derived_profile": derived, "effective": merged}


def decorate_job(j: dict) -> dict:
    for c in JSON_COLS:
        j[c] = json.loads(j[c]) if j.get(c) else {}
    return j

