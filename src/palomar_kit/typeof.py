"""`palomar-kit typeof`: generate a `type_of%` transfer check against an upstream repository.

A Palomar repository and formal-conjectures usually pin different Lean/Mathlib versions,
so the library cannot simply be imported. Instead its module files are concatenated
into one ordinary (non-`module`) Lean file placed next to the upstream import, and each
upstream declaration is proved from the corresponding library theorem:

    theorem transfer_1 : type_of% @Upstream.decl := @Local.thm

If the upstream statement uses definitions with the same bodies as the library's, the
types agree by unfolding and the file compiles; `#print axioms` closes it.

Concatenation must keep the file valid Lean. Two things that are harmless across modules
break in one file, so `ScopeTracker` follows `section`/`namespace`/`mutual`/`end` and:

* drops a `universe` name that is already declared in an enclosing scope (Lean rejects
  `universe u` twice, e.g. when several library files each declare it at top level),
  leaving a `/- … -/` marker where it was;
* closes, at the end of each file, the scopes that file left open (a trailing
  `noncomputable section` or `namespace`), so the next file starts at top level as it did
  as a separate module.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

HEADER_COMMENT = re.compile(r"\A\s*/-(?![-!]).*?-/\s*", re.S)
IMPORT = re.compile(r"^\s*(?:public\s+|private\s+)?(?:meta\s+)?import\s+(?:all\s+)?(\S+)\s*$")
# `@[expose] public section` becomes a plain `section`, so an explicit closing `end` still matches.
SECTION = re.compile(r"^(\s*)(?:@\[expose\]\s+)?public\s+((?:noncomputable\s+)?section\b.*)$")

# Patterns below are matched against code with comments and strings blanked out.
_IDENT = r"(?:«[^»]*»|[^\s«])+"
_OPEN_SECTION = re.compile(
    rf"\s*(?:@\[[^\]]*\]\s*)?(?:(?:public|private|protected|noncomputable|meta)\s+)*section\b\s*({_IDENT})?\s*$")
_NAMESPACE = re.compile(rf"\s*namespace\s+({_IDENT})\s*$")
_MUTUAL = re.compile(r"\s*mutual\s*$")
_END = re.compile(rf"\s*end\b\s*({_IDENT})?\s*$")
_UNIVERSE = re.compile(r"(?P<indent>\s*)universe(?P<names>(?:\s+(?!in\b)[^\s]+)+)(?P<scoped>\s+in\b)?")
_CHAR_LITERAL = re.compile(r"'(?:\\.|[^\\'\n])'")


def blank_comments(text: str) -> str:
    """`text` with comments and string literals replaced by spaces (newlines kept).

    Handles nested `/- … -/` (including doc comments), `--` line comments, string
    literals and character literals, so command keywords inside them are not seen.
    The result has the same length and line structure as `text`.
    """
    out: List[str] = []
    i, n, depth = 0, len(text), 0
    blank = (lambda s: "".join("\n" if c == "\n" else " " for c in s))
    while i < n:
        two = text[i:i + 2]
        if two == "/-" or (depth and two == "-/"):
            depth += 1 if two == "/-" else -1
            out.append("  ")
            i += 2
        elif depth:
            out.append(blank(text[i]))
            i += 1
        elif two == "--":
            end = text.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
            i = end
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(blank(text[i:j]))
            i = j
        elif text[i] == "'" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "_'!?")) \
                and _CHAR_LITERAL.match(text, i):
            j = _CHAR_LITERAL.match(text, i).end()
            out.append(" " * (j - i))
            i = j
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _components(name: str) -> List[str]:
    """`A.«B.C».D` → `["A", "«B.C»", "D"]`."""
    return re.findall(r"«[^»]*»|[^.«]+", name)


class ScopeTracker:
    """Follows Lean scopes across concatenated files and repairs `universe` declarations."""

    def __init__(self) -> None:
        # One entry per scope: (kind, header, universe names declared in it).
        # Entry 0 is the file-level (root) scope and is never popped.
        self.stack: List[Tuple[str, str, Set[str]]] = [("root", "", set())]

    @property
    def depth(self) -> int:
        return len(self.stack) - 1

    def visible(self) -> Set[str]:
        names: Set[str] = set()
        for _, _, declared in self.stack:
            names |= declared
        return names

    def _universe(self, line: str, match: "re.Match[str]") -> str:
        names = match.group("names").split()
        scoped = match.group("scoped") is not None
        visible = self.visible()
        kept: List[str] = []
        dropped: List[str] = []
        for name in names:
            (dropped if name in visible or name in kept else kept).append(name)
        if not scoped:
            self.stack[-1][2].update(kept)
        if not dropped:
            return line
        marker = f"/- palomar-kit typeof: duplicate `universe {' '.join(dict.fromkeys(dropped))}` dropped -/"
        start, end = match.start("indent") + len(match.group("indent")), match.end()
        if kept:
            command = "universe " + " ".join(kept) + (" in" if scoped else "") + " " + marker
        else:
            command = marker
        return line[:start] + command + line[end:]

    def feed(self, text: str) -> str:
        """Process one file body; return it with duplicate universe names dropped."""
        lines = text.split("\n")
        code_lines = blank_comments(text).split("\n")
        out: List[str] = []
        for line, code in zip(lines, code_lines):
            match = _UNIVERSE.match(code)
            if match:
                out.append(self._universe(line, match))
                continue
            out.append(line)
            match = _NAMESPACE.match(code)
            if match:
                self.stack += [("namespace", part, set()) for part in _components(match.group(1))]
                continue
            match = _OPEN_SECTION.match(code)
            if match:
                parts = _components(match.group(1)) if match.group(1) else [""]
                self.stack += [("section", part, set()) for part in parts]
                continue
            if _MUTUAL.match(code):
                self.stack.append(("mutual", "", set()))
                continue
            match = _END.match(code)
            if match:
                count = len(_components(match.group(1))) if match.group(1) else 1
                del self.stack[max(1, len(self.stack) - count):]
        return "\n".join(out)

    def close_to(self, depth: int) -> List[str]:
        """`end` lines closing every scope above `depth` (innermost first), and pop them."""
        closers: List[str] = []
        while self.depth > depth:
            kind, header, _ = self.stack.pop()
            closers.append(f"end {header}" if header and kind != "mutual" else "end")
        return closers


def strip_module(text: str, local_prefixes: Sequence[str]) -> Tuple[List[str], str]:
    """Return (non-local imports, body) of one module file, without module-system syntax."""
    text = HEADER_COMMENT.sub("", text, count=1)
    imports, body = [], []
    for line in text.splitlines():
        m = IMPORT.match(line)
        if m:
            name = m.group(1)
            if not any(name == p or name.startswith(p + ".") for p in local_prefixes):
                imports.append(name)
            continue
        if line.strip() == "module":
            continue
        m = SECTION.match(line)
        body.append(m.group(1) + m.group(2) if m else line)
    return imports, "\n".join(body).strip() + "\n"


def parse_pair(text: str) -> Tuple[str, str]:
    if "=" not in text:
        raise ValueError(f"expected UPSTREAM=LOCAL, got {text!r}")
    upstream, local = (part.strip() for part in text.split("=", 1))
    if not upstream or not local:
        raise ValueError(f"expected UPSTREAM=LOCAL, got {text!r}")
    return upstream, local


def combine_bodies(named_bodies: Sequence[Tuple[str, str]],
                   tracker: Optional[ScopeTracker] = None) -> str:
    """Concatenate file bodies into one valid Lean text (see the module docstring)."""
    tracker = tracker or ScopeTracker()
    parts: List[str] = []
    for name, body in named_bodies:
        start = tracker.depth
        text = tracker.feed(body).rstrip("\n")
        closers = tracker.close_to(start)
        if closers:
            text += "\n-- end of file: close the scopes it left open\n" + "\n".join(closers)
        parts.append(f"-- ===== {name} =====\n{text}\n")
    return "\n".join(parts)


def build_transfer(lib_files: Sequence[Path], upstream_imports: Sequence[str],
                   pairs: Sequence[Tuple[str, str]], local_prefixes: Sequence[str],
                   namespace: str = "PalomarTransfer") -> str:
    imports: List[str] = []
    bodies: List[Tuple[str, str]] = []
    for path in lib_files:
        found, body = strip_module(path.read_text(encoding="utf-8"), local_prefixes)
        imports += [i for i in found if i not in imports]
        bodies.append((path.name, body))
    head = [
        "/-",
        "Generated by `palomar-kit typeof`: a local check, not meant to be committed upstream.",
        "Run from the upstream repository root with `lake env lean <this file>`.",
        "-/",
    ]
    head += [f"import {i}" for i in upstream_imports]
    head += [f"import {i}" for i in imports if i not in upstream_imports]
    transfer = [f"namespace {namespace}", ""]
    for index, (upstream, local) in enumerate(pairs, 1):
        transfer += [f"theorem transfer_{index} : type_of% @{upstream} :=", f"  @{local}", ""]
    transfer.append(f"end {namespace}")
    transfer += [f"#print axioms {namespace}.transfer_{i}" for i in range(1, len(pairs) + 1)]
    # Several module docstrings in one file only trigger a style lint; keep them as comments.
    joined = combine_bodies(bodies).replace("/-!", "/-")
    return "\n".join(head) + "\n\n" + joined + "\n" + "\n".join(transfer) + "\n"
