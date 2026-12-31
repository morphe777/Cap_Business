import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from cap_business.domain.store import PageStore
from cap_business.web.security import MAX_FAILURES, WAIT_SECONDS, Sessions
from tests.conftest import PASSWORD, TOKEN, html


def current(store: PageStore, slug: str = "plan") -> str:
    return store.get(slug).current.id


def test_r_sec_02_every_route_needs_a_session(app: FastAPI, anonymous: TestClient) -> None:
    public = {("GET", "/health"), ("POST", "/login")}
    routes = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    assert public < routes and len(routes) > 12
    extra = {("GET", "/static/app.js"), ("GET", "/static/locales/fr.json"), ("GET", "/docs")}
    for method, path in (routes | extra) - public:
        target = path.replace("{slug}", "accueil").replace("{key}", "k").replace("{name}", "a")
        answer = anonymous.request(method, target, headers={"X-Cap": "1"})
        assert answer.status_code == 401, (method, path)
        assert "Cap Business est prêt" not in answer.text


def test_health_is_open_and_silent(anonymous: TestClient) -> None:
    assert anonymous.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("cookie", ["", "9999999999.", "9999999999.abc", "x.y", "é.é"])
def test_forged_cookie(anonymous: TestClient, cookie: str) -> None:
    headers = {b"cookie": f"cap_session={cookie}".encode()}
    assert anonymous.get("/api/state", headers=headers).status_code == 401


def test_mcp_token_is_not_a_session(anonymous: TestClient) -> None:
    answer = anonymous.get("/api/state", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 401


def test_wrong_password(anonymous: TestClient) -> None:
    answer = anonymous.post("/login", data={"password": "wrong"})
    assert answer.status_code == 401 and "set-cookie" not in answer.headers


def test_session_cookie_is_protected(anonymous: TestClient) -> None:
    answer = anonymous.post(
        "/login", data={"password": PASSWORD}, headers={"X-Forwarded-Proto": "https"}
    )
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie


def test_r_sec_03_five_failures_then_one_minute() -> None:
    now = [1000.0]
    sessions = Sessions(PASSWORD, TOKEN, lambda: now[0])
    for _ in range(MAX_FAILURES):
        assert sessions.login("wrong") is None
    assert sessions.wait_seconds() == WAIT_SECONDS
    assert sessions.login(PASSWORD) is None
    now[0] += WAIT_SECONDS
    assert sessions.login(PASSWORD)


def test_session_expires_and_dies_with_the_password() -> None:
    now = [1000.0]
    sessions = Sessions(PASSWORD, TOKEN, lambda: now[0])
    cookie = sessions.login(PASSWORD)
    assert cookie and sessions.valid(cookie)
    assert not Sessions(PASSWORD + "2", TOKEN, lambda: now[0]).valid(cookie)
    now[0] += 31 * 24 * 3600
    assert not sessions.valid(cookie)


def test_a_write_from_another_site_is_refused(client: TestClient) -> None:
    del client.headers["X-Cap"]
    answer = client.put("/api/data/k", json={"page": "accueil", "value": 1})
    assert answer.status_code == 403


def test_large_bodies_are_refused(client: TestClient) -> None:
    assert client.post("/login", content=b"x" * 70_000).status_code == 413


def test_r_page_02_03_frame_policy(client: TestClient) -> None:
    answer = client.get("/frame/accueil")
    policy = answer.headers["content-security-policy"]
    assert "sandbox allow-scripts;" in policy and "allow-same-origin" not in policy
    assert "default-src 'none'" in policy and "connect-src 'none'" in policy
    assert answer.text.index("RTCPeerConnection") < answer.text.index("<html")
    assert "unsafe" not in policy.split("script-src")[1].split(";")[0]
    shell = client.get("/").headers["content-security-policy"]
    assert "frame-src 'self'" in shell and "frame-ancestors 'none'" in shell


def test_a_page_does_not_open_outside_its_frame(client: TestClient) -> None:
    answer = client.get("/frame/accueil", headers={"Sec-Fetch-Dest": "document"})
    assert answer.status_code == 404


def test_r_data_01_restoring_a_page_keeps_the_data(client: TestClient, store: PageStore) -> None:
    store.create("plan", html("one"), "one")
    first = current(store)
    client.put("/api/data/jalon", json={"page": "plan", "value": True})
    store.save("plan", html("two"), "two", first)
    client.put("/api/data/kpi", json={"page": "plan", "value": 3})
    body = {"version": first, "expected": current(store)}
    assert client.post("/api/pages/plan/restore", json=body).json()["number"] == 3
    assert client.get("/api/data").json()["values"] == {"jalon": True, "kpi": 3}


def test_restore_previous_and_conflict(client: TestClient, store: PageStore) -> None:
    store.create("plan", html("one"), "one")
    first = current(store)
    path = "/api/pages/plan/restore-previous"
    assert client.post(path, json={"expected": first}).status_code == 422
    store.save("plan", html("two"), "two", first)
    assert client.post(path, json={"expected": first}).status_code == 409
    assert client.post(path, json={"expected": current(store)}).status_code == 200
    assert store.read("plan") == html("one")


def test_state_follows_a_change_without_restart(client: TestClient, store: PageStore) -> None:
    before = client.get("/api/state").json()["pages"][0]
    store.save("accueil", html("new", "Nouveau"), "new", before["version"])
    after = client.get("/api/state").json()["pages"][0]
    assert (before["title"], after["title"]) == ("Accueil", "Nouveau")
    assert after["version"] != before["version"]


def test_r_page_06_last_error(client: TestClient, store: PageStore) -> None:
    body = {"version": current(store, "accueil"), "message": "boom\n\x1b[31m" + "x" * 5000}
    assert client.post("/api/pages/accueil/error", json=body).status_code == 204
    error = client.get("/api/pages/accueil/error").json()["error"]
    assert error["message"].startswith("boom") and len(error["message"]) <= 1000
    assert error["message"].isprintable()


@pytest.mark.parametrize("raw", ["", "[]", '{"page": "accueil"}', '{"page": 1, "value": 1}', "{"])
def test_malformed_data_is_refused(client: TestClient, raw: str) -> None:
    answer = client.put("/api/data/k", content=raw, headers={"Content-Type": "application/json"})
    assert answer.status_code == 422
    assert client.get("/api/data").json()["values"] == {}


def test_unusable_folder_still_answers(settings_with_files: TestClient) -> None:
    state = settings_with_files.get("/api/state").json()
    assert state["pages"] == [] and "aucun historique" in state["trouble"]


@pytest.fixture
def settings_with_files(data_dir: Path, request: pytest.FixtureRequest) -> TestClient:
    (data_dir / "pages").mkdir()
    (data_dir / "pages" / "plan.html").write_text("mine")
    client: TestClient = request.getfixturevalue("client")
    return client


def test_texts_and_code_agree() -> None:
    package = Path(__file__).parents[1] / "src" / "cap_business"
    known = set(json.loads((package / "static" / "locales" / "fr.json").read_text()))
    sources = [*package.rglob("*.py"), *package.glob("static/*.js"), *package.glob("static/*.html")]
    code = "\n".join(path.read_text() for path in sources)
    asked = set(re.findall(r"""\bt\(\s*"([^"]+)\"""", code)) | set(
        re.findall(r"\{\{([a-z_]+\.[a-z_]+)\}\}", code)
    )
    assert asked - known == set()
    assert {
        key for key in known if f'"{key}"' not in code and f"{{{{{key}}}}}" not in code
    } == set()
