import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path
    profiles_dir: Path
    printers_file: Path
    orca_bin: str
    orca_xvfb: bool
    database_url: str  # postgresql://user:pw@host:5432/db (UCKSLICE_DATABASE_URL)
    profiles_override_dir: Path | None = None  # user edits overlay the read-only profiles_dir
    uckprint_url: str | None = None  # uckprint API v1 base, e.g. http://192.168.23.78/print/api/v1
    uckprint_token: str | None = None  # upk_ bearer token (secret)
    uckprint_events: bool = True  # follow GET /events for push notifications
    public_url: str | None = None  # https://slice.ruck.io: links to jobs in uckprint (source.url)
    seed_benchmarks: bool = True  # put the calibration benchmark models in the catalog at startup

    @classmethod
    def from_env(cls) -> "Settings":
        data = Path(os.environ.get("UCKSLICE_DATA_DIR", "./data"))
        return cls(
            data_dir=data,
            profiles_dir=Path(os.environ.get("UCKSLICE_PROFILES_DIR", "./profiles")),
            printers_file=Path(os.environ.get("UCKSLICE_PRINTERS_FILE", "./config/printers.yaml")),
            orca_bin=os.environ.get("ORCA_BIN", "orca-slicer"),
            orca_xvfb=os.environ.get("ORCA_XVFB", "0") == "1",
            database_url=os.environ.get("UCKSLICE_DATABASE_URL", ""),
            profiles_override_dir=Path(os.environ.get("UCKSLICE_PROFILES_OVERRIDE_DIR", str(data / "profiles"))),
            uckprint_url=os.environ.get("UCKSLICE_UCKPRINT_URL") or None,
            uckprint_token=os.environ.get("UCKSLICE_UCKPRINT_TOKEN") or None,
            uckprint_events=os.environ.get("UCKSLICE_UCKPRINT_EVENTS", "1") != "0",
            public_url=os.environ.get("UCKSLICE_PUBLIC_URL") or None,
            seed_benchmarks=os.environ.get("UCKSLICE_SEED_BENCHMARKS", "1") != "0",
        )
