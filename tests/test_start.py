import os
import subprocess
import sys
from pathlib import Path

import pytest

from cap_business.config import Settings, open_data_dir
from cap_business.domain.errors import StartupError
from tests.conftest import PASSWORD, TOKEN

GOOD = {"CAP_PASSWORD": PASSWORD, "CAP_MCP_TOKEN": TOKEN}


@pytest.mark.parametrize(
    "change",
    [{"CAP_PASSWORD": ""}, {"CAP_PASSWORD": "secret-11ch"}, {"CAP_MCP_TOKEN": "short-token"}],
)
def test_r_sec_01_missing_or_short_secret(change: dict[str, str]) -> None:
    with pytest.raises(StartupError) as refused:
        Settings.from_env(GOOD | change)
    value = next(iter(change.values()))
    assert not value or value not in str(refused.value)


def test_r_sec_04_secrets_are_not_printed() -> None:
    shown = repr(Settings.from_env(GOOD))
    assert PASSWORD not in shown and TOKEN not in shown


def test_r_dock_04_absent_folder(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "cap_business"],
        env={**os.environ, **GOOD, "CAP_DATA_DIR": str(tmp_path / "absent")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1
    assert "doit être monté" in done.stdout
    assert not (tmp_path / "absent").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
@pytest.mark.parametrize("name", [".", "pages"])
def test_r_dock_04_folder_not_writable(data_dir: Path, name: str) -> None:
    place = data_dir / name
    place.mkdir(exist_ok=True)
    place.chmod(0o555)
    try:
        with pytest.raises(StartupError, match=str(os.geteuid())):
            open_data_dir(data_dir)
    finally:
        place.chmod(0o755)


def test_r_dock_08_one_app_at_a_time(data_dir: Path) -> None:
    with open_data_dir(data_dir), pytest.raises(StartupError):
        open_data_dir(data_dir)
    open_data_dir(data_dir).close()
