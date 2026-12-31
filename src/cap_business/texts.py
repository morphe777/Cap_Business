"""Interface texts. The French file is the only source, shared by the server and the browser."""

import json
from functools import cache
from pathlib import Path

LOCALE_FILE = Path(__file__).parent / "static" / "locales" / "fr.json"


@cache
def texts() -> dict[str, str]:
    loaded: dict[str, str] = json.loads(LOCALE_FILE.read_text(encoding="utf-8"))
    return loaded


def t(key: str, **params: object) -> str:
    return texts()[key].format(**params)
