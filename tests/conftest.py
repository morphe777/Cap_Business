from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cap_business.config import Settings
from cap_business.domain.store import PageStore
from cap_business.web.app import create_app

PASSWORD = "correct horse battery"
TOKEN = "t" * 40


def html(body: str, title: str = "Plan") -> str:
    return f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture
def settings(data_dir: Path) -> Settings:
    return Settings(data_dir=data_dir, password=PASSWORD, mcp_token=TOKEN)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def store(app: FastAPI) -> PageStore:
    found = app.state.pages
    assert isinstance(found, PageStore)
    return found


@pytest.fixture
def anonymous(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, follow_redirects=False, headers={"X-Cap": "1"}) as client:
        assert client.post("/login", data={"password": PASSWORD}).status_code == 303
        yield client
