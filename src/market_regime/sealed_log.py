"""Keep the sealed verification window out of a public log.

GitHub Actions logs of a public repository are public, and the repository's rule
is that nothing from the sealed verification block (2021-01-04 to 2026-12-11)
may be visible outside the job that computed it. The scheduled job therefore runs
with ``MARKET_REGIME_SEALED_LOG=1`` set:

- every ISO date inside the block is printed as ``[sealed]``;
- the values of a record published for a sealed session are not printed at all
  (``signal.main`` prints a count instead; see :func:`market_regime.signal.main`).

The guard is off by default, so a run in a private terminal keeps the full
output. It wraps ``sys.stdout`` and ``sys.stderr`` rather than each print site:
a vendor or a library can quote a date back in an error, and one gateway is
easier to audit than a rule repeated at every ``print``.

Redaction is line-based, so interleaved output still appears whole: a message is
rewritten only once its newline has arrived, and the tail is written on
:func:`guard` exit.
"""

from __future__ import annotations

import io
import os
import re
import sys
from contextlib import contextmanager
from datetime import date
from typing import TextIO

from .segments import is_sealed

ENVIRONMENT_VARIABLE = "MARKET_REGIME_SEALED_LOG"
PLACEHOLDER = "[sealed]"
_TRUTHY = frozenset(("1", "true", "yes", "on"))
# A full ISO date, not part of a longer run of digits and not already rewritten.
_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")


def enabled() -> bool:
    """Whether this process must keep the sealed block out of its output."""
    return os.environ.get(ENVIRONMENT_VARIABLE, "").strip().lower() in _TRUTHY


def redact(message: str) -> str:
    """Rewrite every date of the sealed block in ``message`` as ``[sealed]``."""

    def replacement(match: re.Match[str]) -> str:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        return PLACEHOLDER if is_sealed(day) else match.group(0)

    return _DATE.sub(replacement, message)


class Stream(io.TextIOBase):
    """A text stream that redacts sealed dates one complete line at a time."""

    def __init__(self, wrapped: TextIO):
        self._wrapped = wrapped
        self._pending = ""

    def write(self, text: str) -> int:
        self._pending += text
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            self._wrapped.write(redact(line) + "\n")
        return len(text)

    def flush(self) -> None:
        if self._pending:
            self._wrapped.write(redact(self._pending))
            self._pending = ""
        self._wrapped.flush()

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    @property
    def encoding(self) -> str:  # pragma: no cover - delegated
        return getattr(self._wrapped, "encoding", None) or "utf-8"

    def __getattr__(self, name):  # pragma: no cover - delegated
        return getattr(self._wrapped, name)


@contextmanager
def guard(active: bool | None = None):
    """Wrap stdout and stderr while ``active`` (default: the environment flag)."""
    if active is None:
        active = enabled()
    if not active:
        yield
        return
    previous = sys.stdout, sys.stderr
    streams = Stream(sys.stdout), Stream(sys.stderr)
    sys.stdout, sys.stderr = streams
    try:
        yield
    finally:
        for stream in streams:
            try:
                stream.flush()
            except ValueError:  # pragma: no cover - a closed capture buffer
                pass
        sys.stdout, sys.stderr = previous
