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
    secret_key: str | None  # Fernet key (urlsafe base64) from env
    secret_file: Path
    database_url: str  # postgresql://user:pw@host:5432/db (UCKSLICE_DATABASE_URL)
    profiles_override_dir: Path | None = None  # user edits overlay the read-only profiles_dir

    @classmethod
    def from_env(cls) -> "Settings":
        data = Path(os.environ.get("UCKSLICE_DATA_DIR", "./data"))
        return cls(
            data_dir=data,
            profiles_dir=Path(os.environ.get("UCKSLICE_PROFILES_DIR", "./profiles")),
            printers_file=Path(os.environ.get("UCKSLICE_PRINTERS_FILE", "./config/printers.yaml")),
            orca_bin=os.environ.get("ORCA_BIN", "orca-slicer"),
            orca_xvfb=os.environ.get("ORCA_XVFB", "0") == "1",
            secret_key=os.environ.get("UCKSLICE_SECRET_KEY"),
            secret_file=Path(os.environ.get("UCKSLICE_SECRET_FILE", str(data / "secret.key"))),
            database_url=os.environ.get("UCKSLICE_DATABASE_URL", ""),
            profiles_override_dir=Path(os.environ.get("UCKSLICE_PROFILES_OVERRIDE_DIR", str(data / "profiles"))),
        )
