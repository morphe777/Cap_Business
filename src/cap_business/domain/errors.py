"""Refusals. A refusal changes nothing and says why (R-MCP-05)."""

from cap_business.texts import t


class Refusal(Exception):
    """The request is understood and refused. `code` is a key of the text file."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(t(code, **params))
        self.code = code


class Invalid(Refusal):
    pass


class NotFound(Refusal):
    pass


class Conflict(Refusal):
    pass


class TooMany(Refusal):
    pass


class Unavailable(Refusal):
    """The data on disk cannot be used. Nothing is written over it."""


class StartupError(Exception):
    """The app must not start."""
