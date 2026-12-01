"""A small YAML reader for `formalization.yaml`, using only the standard library.

It covers the block-style subset that metadata files use: nested mappings,
sequences (including sequences of mappings), quoted and plain scalars, folded
(`>`, `>-`) and literal (`|`, `|-`) block scalars, flow sequences such as
`["math.CO"]`, comments, booleans, integers and null. Anchors, tags and
multi-document streams are not supported and raise `YamlError`.
"""

from __future__ import annotations

import json
import re
from typing import Any, List, Optional, Tuple

_INT = re.compile(r"^[-+]?(0|[1-9][0-9]*)$")
_FLOAT = re.compile(r"^[-+]?([0-9]+\.[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?$")
_KEY = re.compile(r"""^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s#'"\-\[\]{}][^:#]*?|-[^\s:#][^:#]*?)\s*:(?:\s+(.*))?$""")
_BLOCK = re.compile(r"^([|>])([+-]?)([1-9]?)\s*(#.*)?$")


class YamlError(ValueError):
    pass


def _indent(line: str) -> int:
    stripped = line.lstrip(" ")
    if stripped.startswith("\t"):
        raise YamlError("tabs are not allowed for indentation")
    return len(line) - len(stripped)


def _strip_plain_comment(text: str) -> str:
    """Remove a trailing ` # comment` from a plain (unquoted) scalar."""
    m = re.search(r"(^|\s)#", text)
    return text[: m.start()].rstrip() if m else text.rstrip()


def _double_quoted(text: str) -> Tuple[str, str]:
    """Parse a leading double-quoted scalar; return (value, rest)."""
    i, out = 1, []
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 1
            if i >= len(text):
                break
            esc = text[i]
            simple = {"n": "\n", "t": "\t", "\\": "\\", '"': '"', "/": "/", "0": "\0",
                      "r": "\r", " ": " ", "N": "\u0085", "_": " ", "e": "\x1b",
                      "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
            if esc in simple:
                out.append(simple[esc])
            elif esc in "xuU":
                width = {"x": 2, "u": 4, "U": 8}[esc]
                out.append(chr(int(text[i + 1:i + 1 + width], 16)))
                i += width
            else:
                raise YamlError(f"unknown escape \\{esc}")
        elif ch == '"':
            return "".join(out), text[i + 1:]
        else:
            out.append(ch)
        i += 1
    raise YamlError("unterminated double-quoted scalar")


def _single_quoted(text: str) -> Tuple[str, str]:
    i, out = 1, []
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), text[i + 1:]
        out.append(text[i])
        i += 1
    raise YamlError("unterminated single-quoted scalar")


def _split_flow(inner: str) -> List[str]:
    items, depth, quote, current, i = [], 0, None, "", 0
    while i < len(inner):
        ch = inner[i]
        if quote:
            current += ch
            if ch == "\\" and quote == '"' and i + 1 < len(inner):
                current += inner[i + 1]
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            current += ch
        elif ch in "[{":
            depth += 1
            current += ch
        elif ch in "]}":
            depth -= 1
            current += ch
        elif ch == "," and depth == 0:
            items.append(current.strip())
            current = ""
        else:
            current += ch
        i += 1
    if current.strip():
        items.append(current.strip())
    return items


def _plain(text: str) -> Any:
    if text in ("", "~", "null", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if _INT.match(text):
        return int(text)
    if _FLOAT.match(text):
        return float(text)
    return text


def parse_scalar(text: str) -> Any:
    """Parse an inline value (quoted, plain or flow collection)."""
    text = text.strip()
    if not text:
        return None
    if text.startswith(("&", "*", "!")):
        raise YamlError(f"anchors, aliases and tags are not supported: {text}")
    if text.startswith('"'):
        value, rest = _double_quoted(text)
    elif text.startswith("'"):
        value, rest = _single_quoted(text)
    elif text.startswith("["):
        end = _matching(text, "[", "]")
        rest = text[end + 1:]
        value = [parse_scalar(item) for item in _split_flow(text[1:end])]
    elif text.startswith("{"):
        end = _matching(text, "{", "}")
        rest = text[end + 1:]
        value = {}
        for item in _split_flow(text[1:end]):
            m = _KEY.match(item)
            if not m:
                raise YamlError(f"cannot parse flow mapping entry: {item}")
            value[_key(m.group(1))] = parse_scalar(m.group(2) or "")
    else:
        return _plain(_strip_plain_comment(text))
    rest = rest.strip()
    if rest and not rest.startswith("#"):
        raise YamlError(f"unexpected text after value: {rest}")
    return value


def _matching(text: str, open_ch: str, close_ch: str) -> int:
    depth, quote = 0, None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
    raise YamlError(f"unterminated flow collection: {text}")


def _key(raw: str) -> str:
    if raw.startswith('"'):
        return _double_quoted(raw)[0]
    if raw.startswith("'"):
        return _single_quoted(raw)[0]
    return raw.strip()


class _Parser:
    def __init__(self, text: str):
        self.lines = text.replace("\r\n", "\n").split("\n")
        self.i = 0

    # -- navigation
    def _significant(self) -> Optional[int]:
        """Index of the next non-blank, non-comment line (without consuming it)."""
        j = self.i
        while j < len(self.lines):
            stripped = self.lines[j].strip()
            if stripped and not stripped.startswith("#"):
                if stripped in ("---", "..."):
                    if stripped == "---" and j == 0:
                        j += 1
                        continue
                    raise YamlError("multi-document streams are not supported")
                return j
            j += 1
        return None

    def parse(self) -> Any:
        j = self._significant()
        if j is None:
            return None
        self.i = j
        value = self._block(_indent(self.lines[j]))
        if self._significant() is not None:
            k = self._significant()
            raise YamlError(f"line {k + 1}: unexpected content: {self.lines[k].strip()}")
        return value

    def _block(self, indent: int) -> Any:
        j = self._significant()
        content = self.lines[j].strip()
        if content == "-" or content.startswith("- "):
            return self._sequence(indent)
        return self._mapping(indent)

    # -- collections
    def _mapping(self, indent: int) -> dict:
        result: dict = {}
        while True:
            j = self._significant()
            if j is None:
                return result
            line = self.lines[j]
            ind = _indent(line)
            content = line.strip()
            if ind < indent or (ind == indent and (content == "-" or content.startswith("- "))):
                return result
            if ind > indent:
                raise YamlError(f"line {j + 1}: unexpected indentation")
            m = _KEY.match(content)
            if not m:
                raise YamlError(f"line {j + 1}: expected 'key: value', got: {content}")
            key = _key(m.group(1))
            if key in result:
                raise YamlError(f"line {j + 1}: duplicate key {key!r}")
            rest = (m.group(2) or "").strip()
            self.i = j + 1
            result[key] = self._value_after_key(rest, indent, j)

    def _value_after_key(self, rest: str, indent: int, j: int) -> Any:
        block = _BLOCK.match(rest)
        if block:
            return self._block_scalar(block.group(1), block.group(2), indent)
        if rest == "" or rest.startswith("#"):
            k = self._significant()
            if k is None:
                return None
            ind = _indent(self.lines[k])
            content = self.lines[k].strip()
            if ind > indent:
                return self._block(ind)
            if ind == indent and (content == "-" or content.startswith("- ")):
                return self._sequence(indent)
            return None
        if rest.startswith('"') and not self._closed_double(rest):
            return self._multiline_double(rest, j)
        value = parse_scalar(rest)
        if isinstance(value, str) and not rest.startswith(("'", '"', "[", "{")):
            value = self._plain_continuation(value, indent)
        return value

    @staticmethod
    def _closed_double(text: str) -> bool:
        try:
            _double_quoted(text)
            return True
        except YamlError:
            return False

    def _multiline_double(self, first: str, j: int) -> str:
        parts = [first]
        while self.i < len(self.lines):
            parts.append(self.lines[self.i].strip())
            self.i += 1
            joined = " ".join(p for p in parts if p != "")
            if self._closed_double(joined):
                return parse_scalar(joined)
        raise YamlError(f"line {j + 1}: unterminated double-quoted scalar")

    def _plain_continuation(self, value: str, indent: int) -> str:
        while True:
            k = self._significant()
            if k is None or _indent(self.lines[k]) <= indent:
                return value
            content = self.lines[k].strip()
            if _KEY.match(content) or content.startswith("- "):
                raise YamlError(f"line {k + 1}: unexpected indentation")
            value = f"{value} {_strip_plain_comment(content)}"
            self.i = k + 1

    def _sequence(self, indent: int) -> list:
        result: list = []
        while True:
            j = self._significant()
            if j is None:
                return result
            line = self.lines[j]
            ind = _indent(line)
            content = line.strip()
            if ind != indent or not (content == "-" or content.startswith("- ")):
                if ind > indent:
                    raise YamlError(f"line {j + 1}: unexpected indentation")
                return result
            item = content[1:].strip()
            if item == "" or item.startswith("#"):
                self.i = j + 1
                k = self._significant()
                if k is None or _indent(self.lines[k]) <= indent:
                    result.append(None)
                else:
                    result.append(self._block(_indent(self.lines[k])))
                continue
            block = _BLOCK.match(item)
            if block:
                self.i = j + 1
                result.append(self._block_scalar(block.group(1), block.group(2), indent))
                continue
            if _KEY.match(item):
                # A mapping inside a sequence item: re-indent its first line.
                child = indent + (len(content) - len(item))
                self.lines[j] = " " * child + item
                self.i = j
                result.append(self._mapping(child))
                continue
            self.i = j + 1
            value = parse_scalar(item)
            if isinstance(value, str) and not item.startswith(("'", '"', "[", "{")):
                value = self._plain_continuation(value, indent)
            result.append(value)

    # -- block scalars
    def _block_scalar(self, style: str, chomp: str, indent: int) -> str:
        lines: List[str] = []
        block_indent: Optional[int] = None
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.strip() == "":
                lines.append("")
                self.i += 1
                continue
            ind = _indent(line)
            if ind <= indent:
                break
            if block_indent is None:
                block_indent = ind
            if ind < block_indent:
                break
            lines.append(line[block_indent:])
            self.i += 1
        # Trailing blank lines belong to chomping, not content.
        trailing = 0
        while lines and lines[-1] == "":
            lines.pop()
            trailing += 1
        if style == "|":
            text = "\n".join(lines)
        else:
            text, previous_blank = "", False
            for idx, line in enumerate(lines):
                if line == "":
                    text += "\n"
                    previous_blank = True
                    continue
                if idx == 0 or previous_blank or line.startswith(" "):
                    text += line
                else:
                    text += " " + line
                previous_blank = False
        if not lines:
            return ""
        if chomp == "-":
            return text
        if chomp == "+":
            return text + "\n" * (trailing + 1)
        return text + "\n"


def loads(text: str) -> Any:
    """Parse a YAML document of the supported subset."""
    return _Parser(text).parse()


def load(path) -> Any:
    with open(path, encoding="utf-8") as handle:
        return loads(handle.read())
