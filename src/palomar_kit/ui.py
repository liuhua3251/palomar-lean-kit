"""Terminal output: colours (respecting NO_COLOR), symbols and check reports."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import List, Optional

SYMBOLS = {"pass": "✔", "fail": "✖", "warn": "⚠", "skip": "○", "info": "•"}
COLORS = {"pass": "32", "fail": "31", "warn": "33", "skip": "90", "info": "36"}


def use_color(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(stream, "isatty") and stream.isatty()


def paint(code: str, text: str, stream=None) -> str:
    return f"\033[{code}m{text}\033[0m" if use_color(stream) else text


def bold(text: str) -> str:
    return paint("1", text)


def dim(text: str) -> str:
    return paint("2", text)


def heading(text: str) -> None:
    print()
    print(bold(text))


@dataclass
class Result:
    """The outcome of one check."""

    name: str
    status: str  # pass | fail | warn | skip | info
    summary: str = ""
    details: List[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.status == "fail"

    def to_dict(self) -> dict:
        return {"name": self.name, "status": self.status, "summary": self.summary,
                "details": self.details}


def print_result(result: Result, verbose: bool = False) -> None:
    symbol = paint(COLORS[result.status], SYMBOLS[result.status])
    line = f"  {symbol} {result.name}"
    if result.summary:
        line += dim(f" — {result.summary}")
    print(line)
    limit = None if verbose or result.status in ("fail", "warn") else 0
    shown = result.details if limit is None else result.details[:limit]
    for detail in shown:
        print(f"      {detail}")


def print_report(results: List[Result], as_json: bool = False,
                 verbose: bool = False) -> int:
    """Print all results and return a process exit code (1 if anything failed)."""
    failed = sum(r.failed for r in results)
    warned = sum(r.status == "warn" for r in results)
    if as_json:
        print(json.dumps({"ok": failed == 0, "results": [r.to_dict() for r in results]},
                         indent=2, ensure_ascii=False))
        return 1 if failed else 0
    for result in results:
        print_result(result, verbose)
    print()
    passed = sum(r.status == "pass" for r in results)
    tail = f"{passed} passed, {failed} failed, {warned} warnings"
    if failed:
        print(paint(COLORS["fail"], f"✖ {tail}"))
    else:
        print(paint(COLORS["pass"], f"✔ {tail}"))
    return 1 if failed else 0


def confirm(prompt: str, expected: str = "yes", stream_in=None) -> bool:
    """Ask the human to type `expected`; never succeeds on a non-interactive stdin."""
    stream_in = stream_in or sys.stdin
    if not hasattr(stream_in, "isatty") or not stream_in.isatty():
        return False
    try:
        answer = input(f"{prompt} [type '{expected}' to continue] ")
    except EOFError:
        return False
    return answer.strip() == expected


def warn(message: str) -> None:
    sys.stdout.flush()
    print(paint(COLORS["warn"], f"⚠ {message}"), file=sys.stderr)


def error(message: str) -> None:
    sys.stdout.flush()
    print(paint(COLORS["fail"], f"✖ {message}"), file=sys.stderr)


def ok(message: str) -> None:
    print(paint(COLORS["pass"], f"✔ {message}"))


def note(message: Optional[str] = None) -> None:
    print(dim(message or ""))
