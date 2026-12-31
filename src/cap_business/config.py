"""Configuration by environment variables, and the checks made before starting."""

import fcntl
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import IO

from cap_business.domain.errors import StartupError
from cap_business.texts import t

ROOT = Path(__file__).resolve().parents[2]
VERSION = version("cap-business")
MIN_PASSWORD = 12
MIN_TOKEN = 32


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    password: str = field(repr=False)
    mcp_token: str = field(repr=False)
    host: str = "0.0.0.0"  # noqa: S104 - reached through the reverse proxy
    port: int = 8000
    commit: str = "dev"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        """R-SEC-01: no default secret, and the message never shows the value (R-SEC-04)."""
        for name, minimum in (("CAP_PASSWORD", MIN_PASSWORD), ("CAP_MCP_TOKEN", MIN_TOKEN)):
            if len(env.get(name, "")) < minimum:
                raise StartupError(t("start.secret", name=name, min=minimum))
        return cls(
            data_dir=Path(env.get("CAP_DATA_DIR") or "/data"),
            password=env["CAP_PASSWORD"],
            mcp_token=env["CAP_MCP_TOKEN"],
            host=env.get("CAP_HOST") or cls.host,
            port=int(env.get("CAP_PORT") or cls.port),
            commit=env.get("CAP_COMMIT") or cls.commit,
        )


def open_data_dir(folder: Path) -> IO[bytes]:
    """R-DOCK-04, R-DOCK-05, R-DOCK-08. The returned lock lasts as long as the file stays open."""
    if not folder.is_dir():
        raise StartupError(t("start.data_missing", folder=folder))
    for place in (folder, folder / "pages"):
        if not place.exists():
            continue
        try:
            with tempfile.TemporaryFile(dir=place):
                pass
        except OSError as error:
            raise StartupError(
                t(
                    "start.data_not_writable",
                    folder=place,
                    uid=os.geteuid(),
                    gid=os.getegid(),
                    owner=place.stat().st_uid,
                    group=place.stat().st_gid,
                )
            ) from error
    lock = (folder / ".verrou").open("ab")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock.close()
        raise StartupError(t("start.data_in_use", folder=folder)) from error
    return lock
