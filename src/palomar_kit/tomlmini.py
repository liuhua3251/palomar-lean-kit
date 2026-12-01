"""A minimal TOML reader for Lake configuration files (`lakefile.toml`).

Supports what Lake files use in practice: `[table]`, `[[array.of.tables]]`,
`key = "string" | 'literal' | integer | float | boolean | [array]`, dotted keys
and comments. It is not a general TOML implementation.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

_KEY = r'(?:[A-Za-z0-9_\-]+|"[^"]*")'


class TomlError(ValueError):
    pass


def _split_key(key: str) -> List[str]:
    parts = re.findall(r'"([^"]*)"|([A-Za-z0-9_\-]+)', key)
    return [a or b for a, b in parts]


def _strip_comment(line: str) -> str:
    out, quote = [], None
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out).strip()


def _value(text: str) -> Any:
    text = text.strip()
    if text.startswith('"'):
        return json.loads(text)
    if text.startswith("'"):
        if not text.endswith("'"):
            raise TomlError(f"unterminated literal string: {text}")
        return text[1:-1]
    if text.startswith("["):
        inner = text[1:-1].strip()
        if not inner:
            return []
        items, depth, quote, current = [], 0, None, ""
        for ch in inner:
            if quote:
                current += ch
                if ch == quote:
                    quote = None
                continue
            if ch in "\"'":
                quote = ch
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            elif ch == "," and depth == 0:
                items.append(current)
                current = ""
                continue
            current += ch
        if current.strip():
            items.append(current)
        return [_value(item) for item in items if item.strip()]
    if text in ("true", "false"):
        return text == "true"
    try:
        return int(text.replace("_", ""))
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        raise TomlError(f"unsupported TOML value: {text}") from None


def loads(text: str) -> Dict[str, Any]:
    root: Dict[str, Any] = {}
    current = root
    pending = ""
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if pending:
            line = pending + " " + line
            pending = ""
        if not line:
            continue
        if line.count("[") > line.count("]") and "=" in line:
            pending = line  # multi-line array
            continue
        if line.startswith("[["):
            keys = _split_key(line[2:-2])
            table = root
            for key in keys[:-1]:
                table = table.setdefault(key, {})
                if isinstance(table, list):
                    table = table[-1]
            arr = table.setdefault(keys[-1], [])
            arr.append({})
            current = arr[-1]
        elif line.startswith("["):
            keys = _split_key(line[1:-1])
            table = root
            for key in keys:
                table = table.setdefault(key, {})
                if isinstance(table, list):
                    table = table[-1]
            current = table
        else:
            key, sep, value = line.partition("=")
            if not sep:
                raise TomlError(f"cannot parse line: {raw}")
            keys = _split_key(key.strip())
            table = current
            for k in keys[:-1]:
                table = table.setdefault(k, {})
            table[keys[-1]] = _value(value)
    return root
