import shutil
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from uckslice.config import Settings
from uckslice.main import create_app

HERE = Path(__file__).parent


@pytest.fixture
def fake_orca(tmp_path):
    p = tmp_path / "orca-slicer"
    p.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_orca.py'} \"$@\"\n")
    p.chmod(0o755)
    return p


@pytest.fixture
def settings(tmp_path, fake_orca):
    pf = tmp_path / "printers.yaml"
    shutil.copy(HERE.parent / "config" / "printers.yaml", pf)
    return Settings(data_dir=tmp_path / "data", profiles_dir=HERE / "fixtures" / "profiles", printers_file=pf,
                    orca_bin=str(fake_orca), orca_xvfb=False, secret_key=None, secret_file=tmp_path / "data" / "k")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
