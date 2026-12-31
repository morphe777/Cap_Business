"""Routes. They only translate between HTTP and the domain."""

import base64
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp

from cap_business.config import ROOT, VERSION, Settings
from cap_business.domain.data import DataStore
from cap_business.domain.errors import (
    Conflict,
    Invalid,
    NotFound,
    Refusal,
    TooMany,
    Unavailable,
)
from cap_business.domain.page_errors import PageErrors
from cap_business.domain.pages import check_slug, prepare
from cap_business.domain.store import Page, PageStore, Version
from cap_business.texts import t, texts
from cap_business.web.mcp import build_mcp
from cap_business.web.security import (
    COOKIE,
    MCP_PATH,
    SESSION_SECONDS,
    Guard,
    Sessions,
    frame_policy,
    login_policy,
    new_nonce,
)

log = logging.getLogger("cap_business.web")

STATIC = Path(__file__).parents[1] / "static"
IMAGES = ROOT / "images"
SHELL_PATHS = {"/", "/versions"}
STATUS: dict[type[Refusal], int] = {
    Invalid: 422,
    NotFound: 404,
    Conflict: 409,
    TooMany: 429,
    Unavailable: 503,
}
# A page of the largest size, whose every character may be escaped in JSON.
MAX_MCP_BODY = 1024 * 1024


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RestoreBody(Body):
    version: str = Field(max_length=40)
    expected: str = Field(max_length=40)


class RestorePreviousBody(Body):
    expected: str = Field(max_length=40)


class ErrorBody(Body):
    version: str = Field(max_length=40)
    message: str


class DataBody(Body):
    page: str = Field(max_length=40)
    value: Any


def render(name: str, **values: str) -> str:
    """Fill `{{key}}` with a text of the French file or a given value, always escaped."""
    known = texts() | values

    def fill(match: re.Match[str]) -> str:
        return escape(known[match[1]])

    return re.sub(r"\{\{([a-z_.]+)\}\}", fill, (STATIC / name).read_text(encoding="utf-8"))


def version_json(version: Version) -> dict[str, Any]:
    return {
        "id": version.id,
        "number": version.number,
        "date": datetime.fromtimestamp(version.timestamp, UTC).isoformat(),
        "summary": version.summary,
        "deleted": version.deleted,
    }


def page_json(page: Page) -> dict[str, Any]:
    return {
        "slug": page.slug,
        "title": page.title,
        "deleted": page.deleted,
        "version": page.current.id,
        "number": page.current.number,
        "previous": page.previous.number if page.previous else None,
    }


def login_page(status: int, message: str = "") -> HTMLResponse:
    nonce = new_nonce()
    icon = base64.b64encode((IMAGES / "icon.svg").read_bytes()).decode()
    content = render(
        "login.html", nonce=nonce, message=message, icon=f"data:image/svg+xml;base64,{icon}"
    ).replace("/*css*/", (STATIC / "app.css").read_text(encoding="utf-8"))
    return HTMLResponse(content, status, {"Content-Security-Policy": login_policy(nonce)})


def refuse(status: int, code: str, path: str) -> ASGIApp:
    if status == 401 and path in SHELL_PATHS:
        return login_page(401)
    return problem(status, code, t(code))


def problem(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status)


def create_app(settings: Settings, sessions: Sessions | None = None) -> FastAPI:
    pages = PageStore(settings.data_dir / "pages")
    data = DataStore(settings.data_dir)
    errors = PageErrors()
    access = sessions or Sessions(settings.password, settings.mcp_token)
    bridge = (STATIC / "frame.js").read_text(encoding="utf-8")
    # The page's errors are given with the line numbers of its own file.
    bridge = bridge.replace("SHIFT = 0", f"SHIFT = {bridge.count(chr(10))}")

    welcome = (STATIC / "welcome.html").read_text(encoding="utf-8")
    if pages.initialize("accueil", welcome, t("summary.welcome")):
        log.info("%s", t("start.created"))
    elif not pages.available:
        log.warning("%s", t("pages.no_history"))

    mcp = build_mcp(pages, data, errors)
    # Every call carries the token, checked before: there is nothing to gain by DNS rebinding.
    mcp_app = mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_MCP_BODY,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Cap Business", version=VERSION, openapi_url=None, lifespan=lifespan)
    app.router.routes.extend(mcp_app.routes)
    app.state.pages, app.state.data, app.state.errors = pages, data, errors
    app.add_middleware(Guard, sessions=access, refuse=refuse)

    @app.exception_handler(Refusal)
    async def on_refusal(_request: Request, error: Refusal) -> Response:
        return problem(STATUS[type(error)], error.code, str(error))

    @app.exception_handler(RequestValidationError)
    async def on_bad_request(_request: Request, _error: RequestValidationError) -> Response:
        return problem(422, "request.invalid", t("request.invalid"))

    @app.exception_handler(HTTPException)
    async def on_http_error(_request: Request, error: HTTPException) -> Response:
        return problem(error.status_code, "request.unknown", t("request.unknown"))

    # --- Access --------------------------------------------------------------------------------

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/login")
    async def login(request: Request) -> Response:
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        cookie = access.login(form.get("password", [""])[0])
        if cookie is None:
            wait = access.wait_seconds()
            log.warning("login refused")
            if wait:
                return login_page(429, t("login.wait", seconds=wait))
            return login_page(401, t("login.wrong"))
        response = RedirectResponse("/", 303)
        response.set_cookie(
            COOKIE,
            cookie,
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="lax",
            # Only decides about this visitor's own cookie, so the header needs no trusted sender.
            secure="https" in (request.url.scheme, request.headers.get("x-forwarded-proto")),
        )
        return response

    @app.post("/logout")
    async def logout() -> Response:
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    # --- Shell ---------------------------------------------------------------------------------

    @app.get("/")
    @app.get("/versions")
    def shell(request: Request) -> Response:
        view = "versions" if request.url.path == "/versions" else "plan"
        return HTMLResponse(render("index.html", view=view, version=VERSION))

    # Never cached (see COMMON_HEADERS), so an update of the app shows at once.
    app.mount("/static", StaticFiles(directory=STATIC))

    @app.get("/images/{name}")
    def image(name: str) -> Response:
        if name not in {"icon.svg", "icon-512.png", "favicon.ico"}:
            raise HTTPException(404)
        return FileResponse(IMAGES / name)

    @app.get("/frame/{slug}")
    def frame(request: Request, slug: str, v: str | None = None) -> Response:
        # Opened outside its frame, a page would no longer be held by the shell's `frame-src`.
        if request.headers.get("sec-fetch-dest", "iframe") != "iframe":
            raise NotFound("page.frame_only")
        page = prepare(pages.read(slug, v), bridge)
        policy = frame_policy(page.hashes)
        return HTMLResponse(page.content, headers={"Content-Security-Policy": policy})

    # --- API -----------------------------------------------------------------------------------

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        trouble = None
        try:
            known = [page_json(page) for page in pages.all().values()]
        except Unavailable as error:
            known, trouble = [], str(error)
        return {
            "app": {"version": VERSION, "commit": settings.commit},
            "pages": known,
            "data": data.revision(),
            "trouble": trouble,
        }

    @app.get("/api/pages/{slug}/versions")
    def versions(slug: str) -> dict[str, Any]:
        page = pages.get(slug)
        return page_json(page) | {"versions": [version_json(v) for v in page.versions]}

    @app.post("/api/pages/{slug}/restore")
    def restore(slug: str, body: RestoreBody) -> dict[str, Any]:
        return version_json(pages.restore(slug, body.version, body.expected))

    @app.post("/api/pages/{slug}/restore-previous")
    def restore_previous(slug: str, body: RestorePreviousBody) -> dict[str, Any]:
        previous = pages.get(slug).previous
        if previous is None:
            raise Invalid("version.no_previous")
        return version_json(pages.restore(slug, previous.id, body.expected))

    @app.get("/api/pages/{slug}/error")
    def last_error(slug: str) -> dict[str, Any]:
        pages.get(slug)
        return {"error": errors.get(slug)}

    @app.post("/api/pages/{slug}/error", status_code=204)
    def report_error(slug: str, body: ErrorBody) -> None:
        errors.add(slug, pages.get(slug).version(body.version).id, body.message)

    @app.get("/api/data")
    def read_data() -> dict[str, Any]:
        # Revision first: a change in between is only seen as new once more.
        return {"revision": data.revision(), "values": data.read()}

    @app.put("/api/data/{key}")
    def change_data(key: str, body: DataBody) -> dict[str, Any]:
        data.change({key: body.value}, f"page:{check_slug(body.page)}")
        return read_data()

    @app.get("/api/changelog")
    async def changelog() -> dict[str, str]:
        path = ROOT / "CHANGELOG.md"
        return {"text": await run_in_threadpool(path.read_text, "utf-8")}

    return app
