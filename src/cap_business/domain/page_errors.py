"""Last error of each page (R-PAGE-06). In memory: a page still broken says so again."""

from datetime import UTC, datetime

MAX_ERROR_TEXT = 1000


class PageErrors:
    def __init__(self) -> None:
        self._last: dict[str, dict[str, str]] = {}

    def add(self, slug: str, version: str, message: str) -> None:
        printable = "".join(c if c.isprintable() else " " for c in message[:MAX_ERROR_TEXT])
        self._last[slug] = {
            "version": version,
            "message": printable.strip(),
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def get(self, slug: str) -> dict[str, str] | None:
        return self._last.get(slug)
