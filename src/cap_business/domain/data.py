"""Milestones and KPI values, outside the pages repository (R-DATA-01 to R-DATA-03)."""

import hashlib
import json
import math
import os
import re
import threading
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from cap_business.domain.errors import Invalid, TooMany, Unavailable
from cap_business.domain.store import write_atomic

type Value = str | int | float | bool

MAX_DATA_BYTES = 200 * 1024
MAX_TEXT = 2000
MAX_CHANGES_PER_MINUTE = 120
_KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_MAX_INTEGER = 2**53


def check_key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise Invalid("data.bad_key")
    return key


def check_value(value: object) -> Value | None:
    """A text, a number, true or false. None removes the key."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str) and len(value) <= MAX_TEXT:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise Invalid("data.bad_value", max=MAX_TEXT) from error
        return value
    if isinstance(value, int) and abs(value) <= _MAX_INTEGER:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise Invalid("data.bad_value", max=MAX_TEXT)


class DataStore:
    def __init__(self, folder: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.path = folder / "donnees.json"
        self.journal = folder / "journal-donnees.jsonl"
        self._now = now
        self._lock = threading.Lock()
        self._recent: deque[datetime] = deque()

    def read(self) -> dict[str, Value]:
        try:
            loaded = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return {}
        except (ValueError, OSError) as error:
            raise Unavailable("data.unreadable") from error
        if not isinstance(loaded, dict):
            raise Unavailable("data.unreadable")
        return loaded

    def revision(self) -> str:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()[:12]
        except OSError:
            return ""

    def change(self, changes: dict[str, object], author: str) -> dict[str, Value]:
        """Apply every change or none."""
        checked = {check_key(key): check_value(value) for key, value in changes.items()}
        with self._lock:
            before = self.read()
            after = {k: v for k, v in (before | checked).items() if v is not None}
            changed = [key for key in checked if not _same(before.get(key), after.get(key))]
            if not changed:
                return before
            raw = json.dumps(after, ensure_ascii=False, indent=2, sort_keys=True).encode()
            if len(raw) > MAX_DATA_BYTES:
                raise Invalid("data.too_big", max=MAX_DATA_BYTES // 1024)
            now = self._now()
            self._check_pace(now)
            entries = [
                {
                    "date": now.isoformat(timespec="seconds"),
                    "cle": key,
                    "avant": before.get(key),
                    "apres": after.get(key),
                    "auteur": author,
                }
                for key in changed
            ]
            self._write(raw, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))
            return after

    def _write(self, raw: bytes, lines: str) -> None:
        with self.journal.open("ab") as journal:
            size = journal.tell()
            try:
                journal.write(lines.encode())
                journal.flush()
                os.fsync(journal.fileno())
                write_atomic(self.path, raw)
            except OSError:
                journal.truncate(size)
                raise

    def _check_pace(self, now: datetime) -> None:
        """A page looping on cap.set must not fill the disk."""
        while self._recent and (now - self._recent[0]).total_seconds() >= 60:
            self._recent.popleft()
        if len(self._recent) >= MAX_CHANGES_PER_MINUTE:
            raise TooMany("data.too_fast")
        self._recent.append(now)


def _same(left: Value | None, right: Value | None) -> bool:
    return type(left) is type(right) and left == right  # 1 and true are different values
