from pathlib import Path

import pytest

from repofix.config import Settings

PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", repositories_file=PROJECT / "config/repositories.json", backend="local", allow_local=True, test_timeout=15)
