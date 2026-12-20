"""OctoPrint control client (read status/job, start the selected file) using the per-printer API key.

Complements octoprint.py (which only uploads G-code). Async httpx; base_url carries any path prefix."""
import httpx

from .octoprint import OctoPrintError


class OctoPrintControl:
    def __init__(self, base_url: str, api_key: str, timeout: float = 30):
        self.base = base_url.rstrip("/")
        self.headers = {"X-Api-Key": api_key}
        self.timeout = timeout

    async def _req(self, method: str, path: str, json=None, params=None, ok_empty=True):
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.request(method, self.base + path, headers=self.headers, json=json, params=params)
        except httpx.HTTPError as e:
            raise OctoPrintError(f"OctoPrint unreachable: {e}")
        if r.status_code >= 300:
            raise OctoPrintError(f"OctoPrint {method} {path} returned {r.status_code}: {r.text[:300]}")
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            return {"raw": r.text[:500]}

    # --- reads --------------------------------------------------------------------------
    async def printer(self) -> dict:
        try:
            return await self._req("GET", "/api/printer")
        except OctoPrintError as e:
            if "returned 409" in str(e):  # printer not connected/operational
                return {"state": {"text": "Not operational", "flags": {"operational": False}}, "temperature": {}}
            raise

    async def job(self) -> dict:
        return await self._req("GET", "/api/job")

    # --- job control --------------------------------------------------------------------
    async def start_job(self):
        return await self._req("POST", "/api/job", json={"command": "start"})

    async def select_file(self, path: str):
        """Select without printing."""
        return await self._req("POST", f"/api/files/local/{path.lstrip('/')}", json={"command": "select", "print": False})

