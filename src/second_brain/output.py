"""Canonical 8-tag CLI output taxonomy with badge-only colorization and stream-aware TTY checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
import sys
from types import MappingProxyType
from typing import Literal, TextIO

__all__ = [
    "Console",
    "Tag",
    "should_colorize",
    "use_ascii_symbols",
]

Tag = Literal["INFO", "OK", "PASS", "NOTE", "SKIP", "WARN", "FAIL", "ERROR"]

_STDOUT_TAGS: frozenset[Tag] = frozenset({"INFO", "OK", "PASS", "NOTE", "SKIP"})
_STDERR_TAGS: frozenset[Tag] = frozenset({"WARN", "FAIL", "ERROR"})

_ANSI_RESET = "\x1b[0m"
_TAG_ANSI: Mapping[Tag, str] = MappingProxyType(
    {
        "INFO": "\x1b[1;36m",   # bold cyan
        "OK": "\x1b[1;32m",     # bold green
        "PASS": "\x1b[1;32m",   # bold green
        "NOTE": "\x1b[1;94m",   # bold bright blue
        "SKIP": "\x1b[2;94m",   # dim bright blue
        "WARN": "\x1b[1;33m",   # bold yellow
        "FAIL": "\x1b[1;31m",   # bold red
        "ERROR": "\x1b[1;31m",  # bold red
    }
)


def should_colorize(stream: TextIO, *, no_color: bool = False) -> bool:
    """Evaluate ANSI color support per destination stream.

    Precedence: ``--no-color`` > ``FORCE_COLOR=1`` > ``NO_COLOR`` / ``TERM=dumb`` > ``stream.isatty()``.
    """
    if no_color:
        return False
    if os.environ.get("FORCE_COLOR") == "1":
        return True
    if "NO_COLOR" in os.environ and os.environ.get("NO_COLOR", "") != "":
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty()) if callable(isatty) else False


def use_ascii_symbols(*, ascii_only: bool = False) -> bool:
    """Return True only on explicit ``--ascii`` or ``TERM=dumb`` (decoupled from color)."""
    if ascii_only:
        return True
    return os.environ.get("TERM", "").lower() == "dumb"


@dataclass(frozen=True, slots=True)
class Console:
    """Stream-aware emitter using the canonical 8-tag badge-only taxonomy."""

    stdout: TextIO | None = None
    stderr: TextIO | None = None
    no_color: bool = False
    ascii_only: bool = False

    def _out_stream(self) -> TextIO:
        return self.stdout if self.stdout is not None else sys.stdout

    def _err_stream(self) -> TextIO:
        return self.stderr if self.stderr is not None else sys.stderr

    def emit(self, tag: Tag, message: str) -> None:
        """Emit ``[TAG] message`` to stdout or stderr with badge-only colorization."""
        if tag in _STDOUT_TAGS:
            stream = self._out_stream()
        elif tag in _STDERR_TAGS:
            stream = self._err_stream()
        else:
            raise ValueError(f"Unsupported CLI tag: {tag!r}")
        badge = f"[{tag}]"
        if should_colorize(stream, no_color=self.no_color):
            badge = f"{_TAG_ANSI[tag]}{badge}{_ANSI_RESET}"
        stream.write(f"{badge} {message}\n")

    def write_line(self, text: str) -> None:
        self._out_stream().write(f"{text}\n")

    def info(self, message: str) -> None:
        self.emit("INFO", message)

    def ok(self, message: str) -> None:
        self.emit("OK", message)

    def pass_(self, message: str) -> None:
        self.emit("PASS", message)

    def note(self, message: str) -> None:
        self.emit("NOTE", message)

    def skip(self, message: str) -> None:
        self.emit("SKIP", message)

    def warn(self, message: str) -> None:
        self.emit("WARN", message)

    def fail(self, message: str) -> None:
        self.emit("FAIL", message)

    def error(self, message: str) -> None:
        self.emit("ERROR", message)

    @property
    def box_h(self) -> str:
        return "-" if use_ascii_symbols(ascii_only=self.ascii_only) else "─"

    @property
    def branch(self) -> str:
        return "|--" if use_ascii_symbols(ascii_only=self.ascii_only) else "├──"

    @property
    def last_branch(self) -> str:
        return "`--" if use_ascii_symbols(ascii_only=self.ascii_only) else "└──"
