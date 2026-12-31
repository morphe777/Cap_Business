import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cap_business.domain.data import MAX_CHANGES_PER_MINUTE, DataStore
from cap_business.domain.errors import Invalid, Refusal, TooMany, Unavailable


class Clock:
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def data(tmp_path: Path) -> DataStore:
    return DataStore(tmp_path, Clock())


def test_values_are_saved_and_removed(data: DataStore) -> None:
    data.change({"jalon.offre": True, "kpi.ca": 12.5, "note": "é"}, "page:plan")
    assert data.read() == {"jalon.offre": True, "kpi.ca": 12.5, "note": "é"}
    data.change({"note": None}, "page:plan")
    assert "note" not in data.read()


def test_r_data_03_every_change_is_logged(data: DataStore) -> None:
    data.change({"kpi": 1}, "page:plan")
    data.change({"kpi": 1}, "page:plan")
    data.change({"kpi": True}, "mcp")
    lines = [json.loads(line) for line in data.journal.read_text().splitlines()]
    assert [(e["cle"], e["avant"], e["apres"], e["auteur"]) for e in lines] == [
        ("kpi", None, 1, "page:plan"),
        ("kpi", 1, True, "mcp"),
    ]
    assert lines[0]["date"] == "2026-12-31T23:30:00+00:00"


@pytest.mark.parametrize("key", ["", "A", "a b", "../x", "é", "a" * 65, "__proto__", "a\n"])
def test_r_data_02_bad_keys(data: DataStore, key: str) -> None:
    with pytest.raises(Invalid):
        data.change({key: 1}, "page:plan")


@pytest.mark.parametrize(
    "value", [[1], {"a": 1}, "x" * 2001, float("nan"), float("inf"), 10**400, "\ud800"]
)
def test_r_data_02_bad_values_change_nothing(data: DataStore, value: object) -> None:
    with pytest.raises(Invalid):
        data.change({"good": 1, "bad": value}, "page:plan")
    assert data.read() == {}
    assert not data.journal.exists()


def test_r_data_02_total_size(data: DataStore) -> None:
    with pytest.raises(Invalid):
        data.change({f"k{i}": "x" * 2000 for i in range(110)}, "page:plan")
    assert data.read() == {}


def test_a_looping_page_is_slowed_down(tmp_path: Path) -> None:
    clock = Clock()
    data = DataStore(tmp_path, clock)
    for number in range(MAX_CHANGES_PER_MINUTE):
        data.change({"k": number}, "page:plan")
    with pytest.raises(TooMany):
        data.change({"k": -1}, "page:plan")
    clock.now += timedelta(seconds=60)
    data.change({"k": -1}, "page:plan")


def test_unreadable_file_is_never_replaced(data: DataStore) -> None:
    data.path.write_text("{broken")
    with pytest.raises(Unavailable):
        data.change({"k": 1}, "page:plan")
    assert data.path.read_text() == "{broken"


def test_failed_write_leaves_no_log_line(data: DataStore, monkeypatch: pytest.MonkeyPatch) -> None:
    data.change({"k": 1}, "page:plan")
    logged = data.journal.read_text()

    def full(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises((OSError, Refusal)):
        data.change({"k": 2}, "page:plan")
    assert data.read() == {"k": 1}
    assert data.journal.read_text() == logged
