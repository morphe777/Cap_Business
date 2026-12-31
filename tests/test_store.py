import os
import subprocess
from pathlib import Path

import pytest

from cap_business.domain.errors import Conflict, Invalid, NotFound, Refusal, Unavailable
from cap_business.domain.pages import MAX_PAGE_BYTES
from cap_business.domain.store import PageStore
from tests.conftest import html


@pytest.fixture
def store(tmp_path: Path) -> PageStore:
    store = PageStore(tmp_path / "pages")
    store.initialize("accueil", html("welcome"), "Welcome")
    return store


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), *args], check=True, capture_output=True, text=True
    ).stdout


def write(store: PageStore, slug: str, *bodies: str) -> None:
    """One version per body."""
    for body in bodies:
        page = store.all().get(slug)
        if page is None:
            store.create(slug, html(body), body)
        else:
            store.save(slug, html(body), body, page.current.id)


def test_r_ver_02_each_change_is_one_commit_with_its_summary(store: PageStore) -> None:
    write(store, "plan", "one", "two")
    assert git(store.folder, "log", "--format=%s").split("\n")[:2] == ["two", "one"]
    assert [v.number for v in store.get("plan").versions] == [2, 1]
    assert git(store.folder, "status", "--porcelain") == ""
    assert (store.folder / "plan.html").read_text() == html("two")


def test_r_ver_02_summary_is_mandatory(store: PageStore) -> None:
    with pytest.raises(Invalid):
        store.create("plan", html("x"), "  \n ")


def test_r_ver_01_no_remote(store: PageStore) -> None:
    assert git(store.folder, "remote") == ""


def test_r_ver_03_restore_adds_a_version_and_can_be_undone(store: PageStore) -> None:
    write(store, "plan", "one", "two")
    two, one = store.get("plan").versions
    restored = store.restore("plan", one.id, two.id)
    assert restored.number == 3
    assert store.read("plan") == html("one")
    store.restore("plan", two.id, restored.id)
    assert store.read("plan") == html("two")
    assert [v.summary for v in store.get("plan").versions][-2:] == ["two", "one"]


def test_r_ver_03_going_back_works_on_content_refused_today(store: PageStore) -> None:
    write(store, "plan", "one")
    (store.folder / "plan.html").write_bytes(b"\xff no doctype")
    write(store, "plan", "two")
    two, manual, _one = store.get("plan").versions
    store.restore("plan", manual.id, two.id)
    assert "no doctype" in store.read("plan")


def test_r_page_06_previous_keeps_going_back_when_pressed_again(store: PageStore) -> None:
    write(store, "plan", "good", "broken 1", "broken 2")
    seen = []
    while previous := store.get("plan").previous:
        store.restore("plan", previous.id, store.get("plan").current.id)
        seen.append(store.read("plan"))
    assert seen == [html("broken 1"), html("good")]


def test_restoring_the_current_content_is_refused(store: PageStore) -> None:
    write(store, "plan", "one")
    current = store.get("plan").current.id
    with pytest.raises(Invalid):
        store.restore("plan", current, current)


def test_r_mcp_04_stale_version_is_refused_and_changes_nothing(store: PageStore) -> None:
    write(store, "plan", "one")
    read = store.get("plan").current.id
    write(store, "plan", "two")
    head = git(store.folder, "rev-parse", "HEAD")
    with pytest.raises(Conflict):
        store.save("plan", html("mine"), "mine", read)
    with pytest.raises(Conflict):
        store.restore("plan", read, read)
    with pytest.raises(Conflict):
        store.delete("plan", "gone", read)
    assert git(store.folder, "rev-parse", "HEAD") == head
    assert store.read("plan") == html("two")


def test_a_change_elsewhere_is_not_a_conflict(store: PageStore) -> None:
    write(store, "plan", "one")
    read = store.get("plan").current.id
    write(store, "kpi", "other")
    store.save("plan", html("two"), "two", read)
    assert store.read("plan") == html("two")


def test_deleted_page_comes_back_with_its_history(store: PageStore) -> None:
    write(store, "plan", "one")
    store.delete("plan", "Not needed", store.get("plan").current.id)
    assert not (store.folder / "plan.html").exists()
    with pytest.raises(NotFound):
        store.read("plan")
    page = store.get("plan")
    assert page.deleted and page.previous
    store.restore("plan", page.previous.id, page.current.id)
    assert store.read("plan") == html("one")
    assert len(store.get("plan").versions) == 3


def test_r_page_01_five_pages_at_most(store: PageStore) -> None:
    for number in range(4):
        store.create(f"page-{number}", html("x"), "Add")
    with pytest.raises(Invalid):
        store.create("page-9", html("x"), "Add")
    store.delete("page-0", "Room", store.get("page-0").current.id)
    store.create("page-9", html("x"), "Add")
    gone = store.get("page-0")
    with pytest.raises(Invalid):
        store.restore("page-0", gone.versions[1].id, gone.current.id)


@pytest.mark.parametrize(
    "content",
    [
        html("x" * MAX_PAGE_BYTES),
        "<html>no doctype</html>",
        html('<script src="https://cdn.example.test/a.js"></script>'),
        html('<img src="https://example.test/a.png">'),
        html('<img src="/api/data">'),
        html('<iframe srcdoc="x"></iframe>'),
        html('<link rel="stylesheet" href="https://example.test/a.css">'),
        html("<style>@import 'https://example.test/a.css'</style>"),
        html('<meta http-equiv="refresh" content="0;url=https://example.test">'),
        html("<button onclick='x()'>x</button>"),
        html("\x00"),
        html("\ud800"),
    ],
)
def test_r_page_01_refused_content(store: PageStore, content: str) -> None:
    with pytest.raises(Invalid):
        store.create("plan", content, "Add")
    assert "plan" not in store.all()


def test_r_page_01_self_contained_content_is_accepted(store: PageStore) -> None:
    body = (
        '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="><a href="https://example.test">x</a>'
        "<style>i{background:url(data:image/gif;base64,R0lG)}</style><svg><use href='#a'/></svg>"
    )
    store.create("plan", html(body), "Add")


@pytest.mark.parametrize("slug", ["", "../plan", "a/b", "Plan", ".git", "-x", "a" * 41, "é", "a\n"])
def test_page_names_cannot_leave_the_folder(store: PageStore, slug: str) -> None:
    with pytest.raises(Refusal):
        store.create(slug, html("x"), "Add")
    with pytest.raises(Refusal):
        store.read(slug)


def test_r_dock_03_empty_folder_gets_a_welcome_page(store: PageStore) -> None:
    assert list(store.all()) == ["accueil"]


def test_r_dock_03_filled_folder_is_not_touched(store: PageStore) -> None:
    write(store, "plan", "one")
    before = git(store.folder, "rev-parse", "HEAD")
    again = PageStore(store.folder)
    assert not again.initialize("accueil", html("other"), "Welcome")
    assert git(store.folder, "rev-parse", "HEAD") == before
    assert again.read("plan") == html("one")


def test_r_dock_03_files_without_history_are_left_alone(tmp_path: Path) -> None:
    folder = tmp_path / "pages"
    folder.mkdir()
    (folder / "plan.html").write_text("mine")
    store = PageStore(folder)
    assert not store.initialize("accueil", html("x"), "Welcome")
    with pytest.raises(Unavailable):
        store.create("plan", html("x"), "Add")
    assert [p.name for p in folder.iterdir()] == ["plan.html"]
    assert (folder / "plan.html").read_text() == "mine"


def test_the_repository_of_a_parent_folder_is_never_used(tmp_path: Path) -> None:
    git(tmp_path, "init", "--quiet")
    folder = tmp_path / "pages"
    folder.mkdir()
    (folder / "plan.html").write_text("mine")
    with pytest.raises(Unavailable):
        PageStore(folder).all()


def test_manual_edit_is_kept_as_a_version(store: PageStore) -> None:
    write(store, "plan", "one")
    (store.folder / "plan.html").write_text(html("by hand"))
    write(store, "plan", "two")
    page = store.get("plan")
    assert len(page.versions) == 3
    assert store.read("plan", page.versions[1].id) == html("by hand")


def test_r_mcp_05_a_git_failure_changes_nothing(
    store: PageStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(store, "plan", "one")
    real = store._run

    def failing(*args: str, **options: object) -> subprocess.CompletedProcess[bytes]:
        if args[0] == "update-ref":
            return subprocess.CompletedProcess(args, 1, b"", b"broken")
        return real(*args, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "_run", failing)
    with pytest.raises(Unavailable):
        store.save("plan", html("two"), "two", store.get("plan").current.id)
    monkeypatch.undo()
    assert store.read("plan") == html("one")
    assert (store.folder / "plan.html").read_text() == html("one")
    assert not [p for p in os.listdir(store.folder / ".git") if p.startswith("cap-")]
