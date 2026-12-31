import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cap_business.domain.data import DataStore
from cap_business.domain.store import PageStore
from cap_business.web.mcp import guide_text
from tests.conftest import TOKEN, html

type Call = Callable[..., Any]
TOOLS = {
    "guide", "list_pages", "read_page", "create_page", "edit_page", "replace_page",
    "delete_page", "list_versions", "restore_version", "read_data", "change_data", "last_error",
}  # fmt: skip


def send(client: TestClient, method: str, params: dict[str, Any], token: str = TOKEN) -> Any:
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
    )


class Refused(Exception):
    pass


@pytest.fixture
def call(anonymous: TestClient) -> Call:
    def run(tool: str, **arguments: Any) -> Any:
        answer = send(anonymous, "tools/call", {"name": tool, "arguments": arguments})
        result = answer.json()["result"]
        if result["isError"]:
            raise Refused(result["content"][0]["text"])
        structured = result["structuredContent"]
        return structured["result"] if structured.keys() == {"result"} else structured

    return run


def test_r_mcp_01_token_only(client: TestClient) -> None:
    for token in ("", "wrong", TOKEN + "x", TOKEN[:-1]):
        assert send(client, "tools/list", {}, token).status_code == 401
    assert client.post("/mcp", json={}).status_code == 401  # a session is not a token
    assert client.get("/mcp").status_code == 401


def test_r_mcp_02_tools(anonymous: TestClient) -> None:
    tools = send(anonymous, "tools/list", {}).json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["description"] for tool in tools)


def test_the_life_of_a_page(call: Call, store: PageStore) -> None:
    first = call("create_page", slug="plan", content=html("un"), summary="Création")
    changed = call(
        "edit_page",
        slug="plan",
        version=first["version"],
        edits=[{"old_text": "un", "new_text": "deux"}, {"old_text": "deux", "new_text": "trois"}],
        summary="Changement",
    )
    assert call("read_page", slug="plan")["content"] == html("trois")
    assert call("read_page", slug="plan", version=first["version"])["content"] == html("un")
    back = call("restore_version", slug="plan", target=first["version"], version=changed["version"])
    replaced = call(
        "replace_page", slug="plan", version=back["version"], content=html("x"), summary="Refonte"
    )
    assert [v["number"] for v in call("list_versions", slug="plan")] == [4, 3, 2, 1]
    call("delete_page", slug="plan", version=replaced["version"], summary="Fin")
    assert [p["deleted"] for p in call("list_pages") if p["slug"] == "plan"] == [True]


def test_r_mcp_04_page_changed_since_it_was_read(call: Call, store: PageStore) -> None:
    read = call("create_page", slug="plan", content=html("un"), summary="Création")["version"]
    store.save("plan", html("ailleurs"), "Elsewhere", read)
    edits = [{"old_text": "ailleurs", "new_text": "x"}]
    attempts: list[tuple[str, dict[str, Any]]] = [
        ("edit_page", {"edits": edits, "summary": "x"}),
        ("replace_page", {"content": html("x"), "summary": "x"}),
        ("delete_page", {"summary": "x"}),
        ("restore_version", {"target": read}),
    ]
    for tool, arguments in attempts:
        with pytest.raises(Refused, match="a changé depuis la lecture"):
            call(tool, slug="plan", version=read, **arguments)
    assert store.read("plan") == html("ailleurs")
    assert len(store.get("plan").versions) == 2


@pytest.mark.parametrize(
    ("edits", "reason"),
    [
        ([("absent", "x")], "introuvable"),
        ([("", "x")], "introuvable"),
        ([("a", "x")], "présent"),
        ([("mot", "ok"), ("absent", "x")], "introuvable"),
        ([("mot", "<img src=https://example.test/a.png>")], "Ressource externe"),
        ([("mot", "<b onclick=x()>")], "addEventListener"),
    ],
)
def test_r_mcp_03_05_all_or_nothing(
    call: Call, store: PageStore, edits: list[tuple[str, str]], reason: str
) -> None:
    version = call("create_page", slug="plan", content=html("mot a a"), summary="x")["version"]
    with pytest.raises(Refused, match=reason):
        call(
            "edit_page",
            slug="plan",
            version=version,
            edits=[{"old_text": old, "new_text": new} for old, new in edits],
            summary="x",
        )
    assert store.get("plan").current.id == version


def test_the_largest_page_goes_through(call: Call) -> None:
    content = html("\n" * (150 * 1024 - len(html(""))))
    call("create_page", slug="plan", content=content, summary="x")
    assert call("read_page", slug="plan")["content"] == content


def test_data(call: Call, data_dir: Any) -> None:
    call("change_data", changes={"jalon": True, "kpi.ca": 12.5})
    with pytest.raises(Refused):
        call("change_data", changes={"jalon": False, "BAD": 1})
    assert call("read_data") == {"jalon": True, "kpi.ca": 12.5}
    entries = (data_dir / "journal-donnees.jsonl").read_text().splitlines()
    assert {json.loads(entry)["auteur"] for entry in entries} == {"mcp"}


def test_r_mcp_06_guide(call: Call, app: Any) -> None:
    assert isinstance(app.state.data, DataStore)
    call("change_data", changes={"jalon.offre": True})
    guide = call("guide")
    assert guide == guide_text({"jalon.offre": True})
    for told in ("cap.get", "cap.set", "cap.onChange", "cap.open", "150 Ko", "200 Ko", "onclick"):
        assert told in guide
    assert "- `jalon.offre` : true" in guide


def test_last_error_says_if_it_is_about_the_current_version(call: Call, app: Any) -> None:
    first = call("create_page", slug="plan", content=html("un"), summary="x")["version"]
    assert call("last_error", slug="plan") == {"error": None, "current": False}
    app.state.errors.add("plan", first, "boom")
    assert call("last_error", slug="plan")["current"] is True
    call("replace_page", slug="plan", version=first, content=html("deux"), summary="x")
    assert call("last_error", slug="plan")["current"] is False
