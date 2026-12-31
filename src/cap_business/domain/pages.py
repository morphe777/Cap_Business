"""What a page is allowed to be (R-PAGE-01)."""

import base64
import hashlib
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from cap_business.domain.errors import Invalid

MAX_PAGES = 5
MAX_PAGE_BYTES = 150 * 1024
MAX_SUMMARY = 200
MAX_TITLE = 60

_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
_DOCTYPE = re.compile(r"\s*<!doctype html[^>]*>", re.IGNORECASE)
_CSS_EXTERNAL = re.compile(r"@import|url\(\s*['\"]?(?!['\"]?(?:data:|#))", re.IGNORECASE)
_URL_ATTRIBUTES = {"src", "srcset", "poster", "data", "background"}
_FORBIDDEN_TAGS = {"iframe", "frame", "object", "embed", "base", "portal"}


def check_slug(slug: str) -> str:
    if not _SLUG.fullmatch(slug):
        raise Invalid("page.bad_slug")
    return slug


def check_summary(summary: str) -> str:
    clean = " ".join(summary.split())
    if not clean or not clean.isprintable():
        raise Invalid("page.summary_required")
    if len(clean) > MAX_SUMMARY:
        raise Invalid("page.summary_too_long", max=MAX_SUMMARY)
    return clean


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.external: str | None = None
        self.handler: str | None = None
        self._inside = ""
        self._title_done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._inside = tag
        values = {name: (value or "").strip() for name, value in attrs}
        if tag in _FORBIDDEN_TAGS:
            self._refuse(f"<{tag}>")
        if tag == "script" and ("src" in values or "href" in values):
            self._refuse("<script src>")
        if tag == "meta" and values.get("http-equiv", "").lower() == "refresh":
            self._refuse("<meta refresh>")
        if handler := next((name for name in values if name.startswith("on")), None):
            self.handler = self.handler or f"<{tag} {handler}>"
        checked = set(_URL_ATTRIBUTES)
        if tag in {"link", "image", "use", "feimage"}:
            checked |= {"href", "xlink:href"}
        for name in checked & values.keys():
            if values[name] and not values[name].lower().startswith(("data:", "#")):
                self._refuse(f"<{tag} {name}>")
        if _CSS_EXTERNAL.search(values.get("style", "")):
            self._refuse(f"<{tag} style>")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self.title.strip():
            self._title_done = True
        self._inside = ""

    def handle_data(self, data: str) -> None:
        if self._inside == "title" and not self._title_done:
            self.title += data
        elif self._inside == "style" and _CSS_EXTERNAL.search(data):
            self._refuse("<style>")

    def _refuse(self, where: str) -> None:
        self.external = self.external or where


def check_html(content: str) -> bytes:
    """Early, readable refusal. The real barrier is the frame policy, enforced by the browser."""
    try:
        raw = content.encode("utf-8")
    except UnicodeEncodeError as error:
        raise Invalid("page.not_text") from error
    if "\x00" in content:
        raise Invalid("page.not_text")
    if len(raw) > MAX_PAGE_BYTES:
        raise Invalid("page.too_big", max=MAX_PAGE_BYTES // 1024, size=len(raw) // 1024 + 1)
    if not _DOCTYPE.match(content):
        raise Invalid("page.no_doctype")
    parser = _PageParser()
    parser.feed(content)
    parser.close()
    if parser.external:
        raise Invalid("page.external", where=parser.external)
    if parser.handler:
        raise Invalid("page.handler", where=parser.handler)
    return raw


def page_title(content: str, slug: str) -> str:
    parser = _PageParser()
    parser.feed(content)
    title = " ".join(parser.title.split())
    return title[:MAX_TITLE] or slug


# The policy of a page does not cover WebRTC, and a frame created by the page gets it back intact.
# Every script therefore stops unless the bridge has removed it from the window it runs in.
GUARD = "if(self.RTCPeerConnection||self.webkitRTCPeerConnection)throw'';"
_JAVASCRIPT = {"", "module", "text/javascript", "application/javascript"}


@dataclass(frozen=True)
class Prepared:
    content: str
    hashes: tuple[str, ...]  # the only scripts the browser may run, as CSP sources


class _ScriptFinder(HTMLParser):
    """Where the content of each JavaScript element starts and ends.

    Should the browser read the page differently, the hash does not match and nothing runs.
    """

    def __init__(self, content: str) -> None:
        super().__init__(convert_charrefs=True)
        self.spans: list[tuple[int, int]] = []
        self._lines = [0, *(m.end() for m in re.finditer("\n", content))]
        self._start: int | None = None
        self.feed(content)
        self.close()

    def _offset(self) -> int:
        line, column = self.getpos()
        return self._lines[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and (dict(attrs).get("type") or "").strip().lower() in _JAVASCRIPT:
            self._start = self._offset() + len(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._start is not None:
            self.spans.append((self._start, self._offset()))
            self._start = None


def prepare(content: str, bridge: str) -> Prepared:
    """The page as sent to the browser: bridge first (R-PAGE-04), then its own guarded scripts.

    Right after the doctype, the HTML parser opens <html> and <head> by itself and merges the
    page's own tags afterwards, so no page markup has to be recognised.
    """
    content = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    scripts = [bridge]
    parts, done = [], 0
    for start, end in _ScriptFinder(content).spans:
        scripts.append(GUARD + content[start:end])
        parts += [content[done:start], scripts[-1]]
        done = end
    guarded = "".join(parts) + content[done:]
    doctype = _DOCTYPE.match(guarded)
    end = doctype.end() if doctype else 0
    prefix = guarded[:end] or "<!doctype html>"
    return Prepared(
        f"{prefix}<script>{bridge}</script>{guarded[end:]}",
        tuple(dict.fromkeys(_csp_hash(script) for script in scripts)),
    )


def _csp_hash(script: str) -> str:
    digest = hashlib.sha256(script.encode("utf-8", "replace")).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"
