import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS printer_cfg (
  id TEXT PRIMARY KEY, octoprint_url TEXT, api_key_enc TEXT);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  printer TEXT, nozzle TEXT, filament TEXT, brick_layers INTEGER,
  model_name TEXT, model_path TEXT, gcode_path TEXT,
  status TEXT, error TEXT, sent INTEGER DEFAULT 0, log TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, finished_at TEXT);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}
            for col in ("overrides", "derived_profile", "effective_overrides"):  # issues #22/#23
                if col not in cols:
                    self.conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
            self.conn.commit()

    def execute(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def one(self, sql, args=()):
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    def all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]
