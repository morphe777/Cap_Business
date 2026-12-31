"""Full trial on a real image and the real compose file, with a folder mounted from the host.

Run by install/build-and-push.sh, or by hand with CAP_TEST_IMAGE=<image>.
"""

import http.cookiejar
import json
import os
import subprocess
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import PASSWORD, TOKEN, html

ROOT = Path(__file__).parents[1]
COMPOSE = ROOT / "install" / "docker-compose.yml"
IMAGE = os.environ.get("CAP_TEST_IMAGE", "")
PORT = 4669
NAME = "cap-business-trial"
needs_image = pytest.mark.skipif(not IMAGE, reason="CAP_TEST_IMAGE names no image to try")


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout + done.stderr


class Stack:
    def __init__(self, folder: Path) -> None:
        self.data = folder / "data"
        self.data.mkdir()
        self.override = folder / "override.yml"
        cookies = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.web = urllib.request.build_opener(cookies)

    def compose(self, *args: str) -> None:
        done = subprocess.run(
            ["docker-compose", "-p", NAME, "-f", str(COMPOSE), "-f", str(self.override), *args],
            env={
                **os.environ,
                "CAP_PASSWORD": PASSWORD,
                "CAP_MCP_TOKEN": TOKEN,
                "CAP_DATA": str(self.data),
                "CAP_HOST_PORT": str(PORT),
                "CAP_USER": f"{os.getuid()}:{os.getgid()}",
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr

    def start(self, image: str) -> None:
        service = f"{{image: '{image}', container_name: {NAME}}}"
        self.override.write_text(f"services: {{cap-business: {service}}}\n")
        self.compose("up", "-d")
        deadline = time.monotonic() + 20
        while True:
            try:
                assert self.get("/health") == {"status": "ok"}
                return
            except (OSError, urllib.error.URLError):
                assert time.monotonic() < deadline, docker("logs", NAME)
                time.sleep(0.2)

    def get(self, path: str, body: Any = None, method: str | None = None, **headers: str) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{path}",
            data,
            {"X-Cap": "1", "Content-Type": "application/json", **headers},
            method=method,
        )
        return json.loads(self.web.open(request, timeout=10).read())

    def login(self) -> None:
        form = urllib.parse.urlencode({"password": PASSWORD}).encode()
        self.web.open(f"http://127.0.0.1:{PORT}/login", form, timeout=10).read()

    def mcp(self, tool: str, **arguments: Any) -> Any:
        params = {"name": tool, "arguments": arguments}
        answer = self.get(
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
            Authorization=f"Bearer {TOKEN}",
            Accept="application/json, text/event-stream",
        )["result"]
        assert not answer["isError"], answer
        return answer["structuredContent"]


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    stack = Stack(tmp_path)
    yield stack
    if stack.override.exists():
        stack.compose("down")


@pytest.fixture
def newer_image() -> Iterator[str]:
    """Another image, as after an update of the app."""
    tag = "cap-business-trial:newer"
    recipe = f"FROM {IMAGE}\nENV CAP_COMMIT=newer\n"
    subprocess.run(
        ["docker", "build", "-q", "-t", tag, "-"],
        input=recipe, text=True, check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    yield tag
    docker("rmi", tag)


@needs_image
def test_done_when_a_new_container_loses_nothing(newer_image: str, stack: Stack) -> None:
    stack.start(IMAGE)
    stack.login()
    first = stack.mcp("create_page", slug="plan", content=html("un"), summary="Création")
    stack.mcp(
        "edit_page",
        slug="plan",
        version=first["version"],
        edits=[{"old_text": "un", "new_text": "deux"}],
        summary="Changement",
    )
    stack.get("/api/data/jalon", {"page": "plan", "value": True}, "PUT")
    history = stack.get("/api/pages/plan/versions")
    files = sorted(p.name for p in stack.data.iterdir())

    stack.compose("down")
    stack.start(newer_image)

    state = stack.get("/api/state")  # the same session still works
    assert state["app"]["commit"] == "newer"
    assert stack.get("/api/pages/plan/versions") == history
    assert [v["summary"] for v in history["versions"]] == ["Changement", "Création"]
    assert stack.get("/api/data")["values"] == {"jalon": True}
    back = {"expected": history["version"]}
    assert stack.get("/api/pages/plan/restore-previous", back)["number"] == 3
    assert stack.get("/api/data")["values"] == {"jalon": True}
    assert files == [".verrou", "donnees.json", "journal-donnees.jsonl", "pages"]

    # The owner reads and saves the folder from the host, history included.
    assert (stack.data / "pages" / "plan.html").read_text() == html("un")
    log = ["git", "-C", str(stack.data / "pages"), "log", "--format=%s"]
    shown = subprocess.run(log, check=True, capture_output=True, text=True).stdout.splitlines()
    assert len(shown) == 4
    assert PASSWORD not in docker("logs", NAME) and TOKEN not in docker("logs", NAME)


def refusal(*options: str) -> str:
    done = subprocess.run(
        ["docker", "run", "--rm", "-e", f"CAP_PASSWORD={PASSWORD}", *options, IMAGE],
        capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert done.returncode == 1
    return done.stdout


@needs_image
def test_refusals_to_start(tmp_path: Path) -> None:
    token = ("-e", f"CAP_MCP_TOKEN={TOKEN}")
    assert "CAP_MCP_TOKEN" in refusal()
    assert "doit être monté" in refusal(*token)
    tmp_path.chmod(0o555)
    try:
        told = refusal(*token, "-v", f"{tmp_path}:/data", "--user", "12345:12345")
    finally:
        tmp_path.chmod(0o755)
    assert "12345:12345" in told and f"{os.getuid()}:{os.getgid()}" in told


@needs_image
def test_r_dock_06_nothing_personal_in_the_image() -> None:
    command = "ls -A /app; ls /data 2>&1; find / -name '*.html' -path '*pages*' 2>/dev/null; true"
    listed = docker("run", "--rm", "--entrypoint", "sh", IMAGE, "-c", command).split("\n")
    expected = {".venv", "CHANGELOG.md", "LICENSE", "README.md", "images", "pyproject.toml", "src"}
    assert {line for line in listed if line and "/data" not in line} == expected | {"uv.lock"}


def test_the_compose_file_gives_the_version_of_the_app() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert f"image: morphe777/cap-business:{version}\n" in COMPOSE.read_text()
    assert f"## [{version}]" in (ROOT / "CHANGELOG.md").read_text()
