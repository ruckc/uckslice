from pathlib import Path

import httpx


class OctoPrintError(Exception):
    pass


def upload_url(base_url: str) -> str:
    # base_url carries any path prefix (e.g. http://host/a350); never assume host root.
    return base_url.rstrip("/") + "/api/files/local"


def upload_gcode(base_url: str, api_key: str, path: Path, filename: str | None = None,
                 client: httpx.Client | None = None) -> dict:
    """Upload and SELECT the file. print is always false: never auto-start a print."""
    c = client or httpx.Client(timeout=120)
    try:
        with open(path, "rb") as f:
            r = c.post(upload_url(base_url), headers={"X-Api-Key": api_key},
                       data={"select": "true", "print": "false"},
                       files={"file": (filename or path.name, f, "application/octet-stream")})
    except httpx.HTTPError as e:
        raise OctoPrintError(f"upload failed: {e}")
    finally:
        if client is None:
            c.close()
    if r.status_code >= 300:
        raise OctoPrintError(f"OctoPrint returned {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}
