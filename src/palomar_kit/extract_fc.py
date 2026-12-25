"""`palomar-kit extract-fc`: extract a Palomar scaffold from a `formal-conjectures` Lean file.

Parses a `formal-conjectures` `.lean` file using pure Python stdlib (Python 3.9+),
stripping `formal-conjectures`-specific attributes, options, and imports while
respecting Lean comments, docstrings, and string literals. Tracks `namespace`/`end`
scopes to produce exact fully-qualified `theorem_names`, optionally scans
`FormalConjecturesForMathlib/` for custom symbol references, suggests minimal
Mathlib imports, and generates `Challenge.lean`, `Solution.lean`, and
`comparator.json`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from . import STANDARD_AXIOMS
from .typeof import _components, blank_comments

# --------------------------------------------------------------------------- constants / regexes

_DECL_MODIFIERS = r"(?:(?:private|protected|noncomputable|partial|unsafe|meta)\s+)*"
_DECL_KEYWORDS = (
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "structure",
    "inductive",
    "class",
    "instance",
    "axiom",
    "opaque",
    "example",
)
_DECL_START_RE = re.compile(
    rf"^(\s*)({_DECL_MODIFIERS})({'|'.join(_DECL_KEYWORDS)})\b(?:\s+((?:«[^»]*»|[^\s:({{\[⦃])+))?"
)

_IDENT = r"(?:«[^»]*»|[^\s«])+"
_NAMESPACE_RE = re.compile(rf"^\s*namespace\s+({_IDENT})\s*$")
_SECTION_RE = re.compile(
    rf"^\s*(?:@\[[^\]]*\]\s*)?(?:(?:public|private|protected|noncomputable|meta)\s+)*section\b(?:\s+({_IDENT}))?\s*$"
)
_PUBLIC_SECTION_RE = re.compile(
    r"^\s*(?:@\[expose\]\s+)?public\s+(?:noncomputable\s+)?section\s*$"
)
_MUTUAL_RE = re.compile(r"^\s*mutual\s*$")
_END_RE = re.compile(rf"^\s*end\b(?:\s+({_IDENT}))?\s*$")
_IMPORT_RE = re.compile(r"^\s*(?:public\s+|private\s+)?(?:meta\s+)?import\s+(?:all\s+)?(\S+)\s*$")
_MODULE_RE = re.compile(r"^\s*module\s*$")
_PALOMAR_OPTION_RE = re.compile(r"^\s*set_option\s+linter\.style\.formal_proof_palomar\b")
_OPEN_RE = re.compile(r"^\s*open\s+(?:scoped\s+)?(.+?)\s*$")

_FC_IMPORT_PREFIXES = (
    "FormalConjecturesUtil",
    "FormalConjecturesForMathlib",
    "FormalConjectures",
)
_FC_ATTR_RE = re.compile(r"^(?:category|AMS|formal_proof|question)\b")
_SORRY_RE = re.compile(r"(?<![A-Za-z0-9_'])sorry(?![A-Za-z0-9_'!?])")

# Top-level command starters used to find declaration boundaries when bracket depth == 0.
_CMD_STARTER_RE = re.compile(
    rf"^\s*(?:"
    rf"@\[|"
    rf"/--|"
    rf"/-!|"
    rf"/-|"
    rf"#|"
    rf"namespace\b|"
    rf"end\b|"
    rf"mutual\b|"
    rf"(?:(?:public|private|protected|noncomputable|meta)\s+)*section\b|"
    rf"(?:public\s+|private\s+|meta\s+)?import\b|"
    rf"open\b|"
    rf"universe\b|"
    rf"variable\b|"
    rf"set_option\b|"
    rf"attribute\b|"
    rf"{_DECL_MODIFIERS}(?:{'|'.join(_DECL_KEYWORDS)})\b"
    rf")"
)

# Minimal Mathlib import suggestions (matched against comment/string-blanked code).
IMPORT_RULES: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"(?:\bReal\b(?!\.sqrt)|ℝ)"), "Mathlib.Basic.Real.Basic"),
    (re.compile(r"\bReal\.sqrt\b"), "Mathlib.Analysis.Real.Sqrt"),
    (re.compile(r"\bEuclideanSpace\b"), "Mathlib.Analysis.InnerProductSpace.PiL2"),
    (re.compile(r"(?:\bCardinal\b|𝔠|ℵ)"), "Mathlib.SetTheory.Cardinal.Continuum"),
    (re.compile(r"\bMonotone\b"), "Mathlib.Order.Monotone.Basic"),
    (re.compile(r"\bFinset\b"), "Mathlib.Data.Finset.Basic"),
    (re.compile(r"\bSimpleGraph\b"), "Mathlib.Combinatorics.SimpleGraph.Basic"),
)

_THEOREM_KINDS = {"theorem", "lemma"}
_CUSTOM_DEF_KINDS = {"def", "abbrev", "structure", "inductive", "class", "instance", "axiom", "opaque"}

_LEAN_BUILTINS = {
    "Nat", "Int", "Bool", "String", "Char", "Unit", "Empty", "True", "False",
    "Prop", "Type", "Sort", "Option", "List", "Array", "Sum", "Prod", "Sigma",
    "Subtype", "And", "Or", "Not", "Iff", "Eq", "HEq", "Exists", "Forall",
    "Set", "Fin", "Finset", "Filter", "Real", "EReal", "Complex", "Cardinal",
    "SimpleGraph", "EuclideanSpace", "Monotone", "StrictMono", "Tendsto",
    "atTop", "atBot", "Classical", "Function", "Relation", "Order",
    "let", "letI", "have", "show", "fun", "match", "with", "if", "then",
    "else", "by", "sorry", "rfl", "simp", "exact", "apply", "intro", "intros",
    "where", "in", "do", "return", "for", "while", "unless", "mut",
    "theorem", "lemma", "def", "abbrev", "structure", "inductive", "class",
    "instance", "axiom", "opaque", "example", "namespace", "section", "end",
    "open", "scoped", "variable", "universe", "set_option", "attribute",
    "private", "protected", "noncomputable", "partial", "unsafe", "meta",
    "public", "module", "import", "all",
}
_GENERIC_DOT_NAMES = {
    "val", "mk", "coe", "1", "2", "fst", "snd", "sum", "prod", "card", "ncard",
    "length", "map", "id", "mem", "toFun", "invFun", "left_inv", "right_inv",
    "symm", "trans", "refl", "le", "lt", "ge", "gt", "add", "mul", "sub", "div",
    "zero", "one", "neg", "inv", "pow", "log", "exp", "sqrt", "pi", "Ici", "Icc",
    "Ioo", "Ico", "Ioc", "range", "image", "preimage", "univ", "empty", "insert",
    "erase", "filter", "bind", "pure", "get", "set", "nth", "Coprime", "Prime",
    "Infinite", "Finite", "Nonempty", "edgeSet", "verts", "degree", "min", "max",
    "limsup", "liminf", "atTop", "atBot", "primeFactors",
}


# --------------------------------------------------------------------------- dataclasses

@dataclass
class ExtractedDecl:
    name: str
    full_name: str
    kind: str
    statement: str
    namespace: str
    attributes: List[str] = field(default_factory=list)
    has_sorry: bool = False


@dataclass
class ExtractResult:
    source_path: Path
    declarations: List[ExtractedDecl]
    for_mathlib_refs: List[str]
    suggested_imports: List[str]
    challenge_lean: str
    solution_stub: str
    comparator_json: Dict[str, Any]
    notes: List[str] = field(default_factory=list)


# --------------------------------------------------------------------------- internal IR & helpers

@dataclass
class _Item:
    kind: str  # "ns_open" | "ns_close" | "sec_open" | "sec_close" | "cmd" | "decl"
    text: str
    blanked: str
    namespace: str = ""
    decl: Optional[ExtractedDecl] = None
    doc: str = ""
    scoped_prefixes: List[str] = field(default_factory=list)
    scope_name: str = ""


def _qualify(namespace: str, name: str) -> str:
    if not name:
        return namespace
    if name.startswith("_root_."):
        return name[7:]
    return f"{namespace}.{name}" if namespace else name


def _is_fc_import(mod: str) -> bool:
    return any(mod == p or mod.startswith(p + ".") for p in _FC_IMPORT_PREFIXES)


def _bracket_delta(line_blanked: str) -> int:
    delta = 0
    for ch in line_blanked:
        if ch in "([{":
            delta += 1
        elif ch in ")]}":
            delta -= 1
    return delta


def _split_top_level_commas(raw_inner: str, blank_inner: str) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    depth = 0
    start = 0
    for i, ch in enumerate(blank_inner):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            spans.append((start, i))
            start = i + 1
    spans.append((start, len(raw_inner)))
    return spans


def _strip_attr_block(raw_attr: str, blank_attr: str) -> Tuple[List[str], str]:
    """Parse one `@[...]` block; return (all_attrs, cleaned_block_or_empty)."""
    inner_raw = raw_attr[2:-1]
    inner_blank = blank_attr[2:-1]
    all_attrs: List[str] = []
    kept: List[str] = []
    for s, e in _split_top_level_commas(inner_raw, inner_blank):
        item_raw = inner_raw[s:e].strip()
        item_blank = inner_blank[s:e].strip()
        if not item_raw:
            continue
        collapsed = re.sub(r"\s+", " ", item_raw)
        all_attrs.append(collapsed)
        if not _FC_ATTR_RE.match(item_blank):
            kept.append(item_raw)
    cleaned = f"@[{', '.join(kept)}]" if kept else ""
    return all_attrs, cleaned


def _find_matching_bracket(blanked: str, open_idx: int) -> int:
    """Given `blanked[open_idx] == '['`, return index right after matching `]`."""
    depth = 0
    n = len(blanked)
    i = open_idx
    while i < n:
        ch = blanked[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _find_matching_comment_end(text: str, start: int) -> int:
    """Given `text[start:start+2] == '/-'`, return index right after matching `'-/'`."""
    n = len(text)
    i = start
    depth = 0
    while i < n:
        two = text[i:i + 2]
        if two == "/-":
            depth += 1
            i += 2
        elif two == "-/":
            depth -= 1
            i += 2
            if depth == 0:
                return i
        else:
            i += 1
    return n


def _find_top_level_assign(decl_blanked: str, start: int = 0) -> Optional[int]:
    """Find the theorem's proof-body `:=` at bracket depth 0, skipping `let`/`have` `:=`s."""
    depth = 0
    i = start
    n = len(decl_blanked)
    seen_colon = False
    pending_lets = 0
    _LET_KW = {"let", "letI", "let_fun", "have", "haveI"}

    while i < n:
        ch = decl_blanked[i]
        if ch in "([{":
            depth += 1
            i += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
            i += 1
        elif depth == 0:
            if decl_blanked[i:i + 2] == ":=":
                if seen_colon and pending_lets == 0:
                    return i
                if pending_lets > 0:
                    pending_lets -= 1
                i += 2
            elif ch == ":" and not seen_colon:
                seen_colon = True
                i += 1
            elif seen_colon and (ch.isalpha() or ch == "_"):
                j = i + 1
                while j < n and (decl_blanked[j].isalnum() or decl_blanked[j] in "_'"):
                    j += 1
                word = decl_blanked[i:j]
                if word in _LET_KW:
                    pending_lets += 1
                i = j
            else:
                i += 1
        else:
            i += 1
    return None


def _stub_theorem_statement(decl_text: str, decl_blanked: str) -> str:
    """Replace a theorem/lemma's proof body with `:= by\\n  sorry`."""
    assign_idx = _find_top_level_assign(decl_blanked)
    if assign_idx is None:
        return decl_text.rstrip()
    return decl_text[:assign_idx].rstrip() + " := by\n  sorry"


def _has_sorry(decl_blanked: str) -> bool:
    return _SORRY_RE.search(decl_blanked) is not None


def _line_offsets(text: str) -> List[int]:
    offsets = [0]
    for line in text.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


# --------------------------------------------------------------------------- core parser

def _parse_lean_items(text: str) -> Tuple[List[str], List[_Item]]:
    """Parse Lean source into `(preserved_imports, items)`."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blanked = blank_comments(text)
    lines = text.splitlines(keepends=True)
    blines = blanked.splitlines(keepends=True)
    offsets = _line_offsets(text)
    line_shift = [0] * len(lines)

    preserved_imports: List[str] = []
    items: List[_Item] = []

    scope_stack: List[Tuple[str, str]] = []
    pending_docs: List[str] = []
    pending_attrs: List[str] = []
    pending_attr_blocks: List[str] = []
    pending_scoped: List[str] = []

    def current_ns() -> str:
        return ".".join(name for kind, name in scope_stack if kind == "namespace" and name)

    def flush_pending_into_cmds() -> None:
        # Flush stray scoped prefixes / doc comments if no decl follows.
        for sc in pending_scoped:
            items.append(_Item("cmd", sc, blank_comments(sc), namespace=current_ns()))
        pending_scoped.clear()
        pending_docs.clear()
        pending_attrs.clear()
        pending_attr_blocks.clear()

    idx = 0
    num_lines = len(lines)
    seen_code = False

    while idx < num_lines:
        raw_line = lines[idx]
        blank_line = blines[idx]
        stripped_raw = raw_line.strip()
        stripped_blank = blank_line.strip()

        # Blank line
        if not stripped_raw:
            idx += 1
            continue

        # Line comment at top level
        if stripped_raw.startswith("--"):
            idx += 1
            continue

        # Block comment: /-! ... -/, /-- ... -/, or /- ... -/
        if stripped_raw.startswith("/-"):
            col = raw_line.find("/-")
            abs_start = offsets[idx] + col
            abs_end = _find_matching_comment_end(text, abs_start)
            # Advance idx past abs_end
            while idx < num_lines and offsets[idx + 1] <= abs_end:
                idx += 1
            if idx < num_lines and offsets[idx] < abs_end < offsets[idx + 1]:
                # Comment ended mid-line; move to next line
                idx += 1
            block_text = text[abs_start:abs_end]
            if block_text.startswith("/--"):
                pending_docs.append(block_text)
            # Header /- ... -/ and /-! ... -/ are ignored as module prose
            continue

        # `module` header
        if not seen_code and _MODULE_RE.match(stripped_blank):
            idx += 1
            continue

        # `import ...`
        m_imp = _IMPORT_RE.match(stripped_blank)
        if m_imp:
            mod = m_imp.group(1)
            if not _is_fc_import(mod) and mod not in preserved_imports:
                preserved_imports.append(mod)
            idx += 1
            continue

        # `@[expose] public section`
        if _PUBLIC_SECTION_RE.match(stripped_blank):
            seen_code = True
            idx += 1
            continue

        seen_code = True

        # `set_option linter.style.formal_proof_palomar ...`
        if _PALOMAR_OPTION_RE.match(stripped_blank):
            depth = _bracket_delta(blank_line)
            idx += 1
            while idx < num_lines and depth > 0:
                depth += _bracket_delta(blines[idx])
                idx += 1
            continue

        # `@[...]` attribute block (possibly multi-line)
        if stripped_blank.startswith("@["):
            col = blank_line.find("@[")
            abs_start = offsets[idx] + line_shift[idx] + col
            abs_end = _find_matching_bracket(blanked, abs_start + 1)
            raw_attr = text[abs_start:abs_end]
            blank_attr = blanked[abs_start:abs_end]
            attrs, cleaned = _strip_attr_block(raw_attr, blank_attr)
            pending_attrs.extend(attrs)
            if cleaned:
                pending_attr_blocks.append(cleaned)
            # Advance idx past abs_end
            end_line = idx
            while end_line < num_lines and offsets[end_line + 1] <= abs_end:
                end_line += 1
            if end_line < num_lines and offsets[end_line] < abs_end < offsets[end_line + 1]:
                rel = abs_end - offsets[end_line] - line_shift[end_line]
                rest_raw = lines[end_line][rel:]
                rest_blank = blines[end_line][rel:]
                if rest_blank.strip():
                    stripped_tail_raw = rest_raw.lstrip(" \t")
                    stripped_tail_blank = rest_blank.lstrip(" \t")
                    line_shift[end_line] += rel + (len(rest_raw) - len(stripped_tail_raw))
                    lines[end_line] = stripped_tail_raw
                    blines[end_line] = stripped_tail_blank
                    idx = end_line
                    continue
                end_line += 1
            idx = end_line
            continue

        # `namespace X.Y`
        m_ns = _NAMESPACE_RE.match(stripped_blank)
        if m_ns:
            flush_pending_into_cmds()
            parts = _components(m_ns.group(1))
            for part in parts:
                scope_stack.append(("namespace", part))
                items.append(_Item("ns_open", f"namespace {part}", f"namespace {part}",
                                   namespace=current_ns(), scope_name=part))
            idx += 1
            continue

        # `section ...`
        m_sec = _SECTION_RE.match(stripped_blank)
        if m_sec:
            flush_pending_into_cmds()
            sec_name = m_sec.group(1) or ""
            parts = _components(sec_name) if sec_name else [""]
            for part in parts:
                scope_stack.append(("section", part))
                hdr = f"section {part}" if part else "section"
                items.append(_Item("sec_open", raw_line.rstrip("\n") if len(parts) == 1 else hdr,
                                   hdr, namespace=current_ns(), scope_name=part))
            idx += 1
            continue

        # `mutual`
        if _MUTUAL_RE.match(stripped_blank):
            flush_pending_into_cmds()
            scope_stack.append(("mutual", ""))
            items.append(_Item("sec_open", "mutual", "mutual", namespace=current_ns(), scope_name=""))
            idx += 1
            continue

        # `end ...`
        m_end = _END_RE.match(stripped_blank)
        if m_end:
            flush_pending_into_cmds()
            end_target = m_end.group(1)
            count = len(_components(end_target)) if end_target else 1
            for _ in range(count):
                if not scope_stack:
                    break
                kind, sname = scope_stack.pop()
                if kind == "namespace":
                    items.append(_Item("ns_close", f"end {sname}", f"end {sname}",
                                       namespace=current_ns(), scope_name=sname))
                else:
                    closer = f"end {sname}" if sname else "end"
                    items.append(_Item("sec_close", closer, closer,
                                       namespace=current_ns(), scope_name=sname))
            idx += 1
            continue

        # Declaration (`theorem`, `lemma`, `def`, `abbrev`, `structure`, `inductive`, ...)
        m_decl = _DECL_START_RE.match(blank_line)
        if m_decl:
            decl_indent = len(m_decl.group(1))
            decl_kind = m_decl.group(3)
            raw_name = m_decl.group(4) or ""
            # Clean raw_name from original text at same span if needed
            m_decl_raw = _DECL_START_RE.match(raw_line)
            if m_decl_raw and m_decl_raw.group(4):
                raw_name = m_decl_raw.group(4)
            # Strip trailing `:` or `=` if glued? Lean requires space before `:`/`(`, handled by regex,
            # but guard against `theorem foo:` without space.
            if ":" in raw_name and not raw_name.startswith("«"):
                raw_name = raw_name.split(":", 1)[0]

            start_idx = idx
            depth = _bracket_delta(blank_line)
            idx += 1
            while idx < num_lines:
                cur_raw = lines[idx]
                cur_blank = blines[idx]
                if depth <= 0:
                    cur_indent = len(cur_raw) - len(cur_raw.lstrip(" \t"))
                    cur_s = cur_blank.strip()
                    cur_raw_s = cur_raw.strip()
                    if cur_indent <= decl_indent and (
                        _CMD_STARTER_RE.match(cur_blank)
                        or (cur_raw_s.startswith("/--") or cur_raw_s.startswith("/-!"))
                    ):
                        break
                depth += _bracket_delta(cur_blank)
                idx += 1

            # Trim trailing blank lines and trailing top-level `--` comments belonging to next item
            end_idx = idx
            while end_idx > start_idx + 1:
                tail_raw = lines[end_idx - 1].strip()
                if not tail_raw or (tail_raw.startswith("--") and
                                    (len(lines[end_idx - 1]) - len(lines[end_idx - 1].lstrip(" \t"))) <= decl_indent):
                    end_idx -= 1
                else:
                    break

            decl_body_raw = "".join(lines[start_idx:end_idx]).rstrip("\n")
            decl_body_blank = "".join(blines[start_idx:end_idx]).rstrip("\n")
            if pending_attr_blocks:
                decl_text = "\n".join(pending_attr_blocks) + "\n" + decl_body_raw
                decl_blank = "\n".join(pending_attr_blocks) + "\n" + decl_body_blank
            else:
                decl_text = decl_body_raw
                decl_blank = decl_body_blank

            ns = current_ns()
            full_name = _qualify(ns, raw_name)
            has_sorry = _has_sorry(decl_blank)
            decl = ExtractedDecl(
                name=raw_name,
                full_name=full_name,
                kind=decl_kind,
                statement=decl_text,
                namespace=ns,
                attributes=list(pending_attrs),
                has_sorry=has_sorry,
            )
            doc = "\n".join(pending_docs)
            items.append(_Item(
                kind="decl",
                text=decl_text,
                blanked=decl_blank,
                namespace=ns,
                decl=decl,
                doc=doc,
                scoped_prefixes=list(pending_scoped),
            ))
            pending_docs.clear()
            pending_attrs.clear()
            pending_attr_blocks.clear()
            pending_scoped.clear()
            continue

        # Scoped command ending with `in` (e.g., `open scoped Classical in`, `universe u in`, `set_option ... in`)
        start_idx = idx
        depth = _bracket_delta(blank_line)
        idx += 1
        while idx < num_lines and depth > 0:
            depth += _bracket_delta(blines[idx])
            idx += 1
        cmd_raw = "".join(lines[start_idx:idx]).rstrip("\n")
        cmd_blank = "".join(blines[start_idx:idx]).rstrip("\n")
        if re.search(r"\bin\s*$", cmd_blank):
            pending_scoped.append(cmd_raw)
        else:
            items.append(_Item("cmd", cmd_raw, cmd_blank, namespace=current_ns()))

    flush_pending_into_cmds()
    return preserved_imports, items


# --------------------------------------------------------------------------- FormalConjecturesForMathlib scan

def scan_for_mathlib_symbols(fc_root: Union[str, Path]) -> Tuple[Set[str], Dict[str, List[str]]]:
    """Scan `fc_root/FormalConjecturesForMathlib/` for defined declarations.

    Returns `(full_names, short_to_full)` where `short_to_full` maps the trailing
    identifier segment to matching fully-qualified declaration names.
    """
    root = Path(fc_root)
    fm_dir = root / "FormalConjecturesForMathlib"
    if not fm_dir.is_dir():
        if root.name == "FormalConjecturesForMathlib" and root.is_dir():
            fm_dir = root
        else:
            return set(), {}

    full_names: Set[str] = set()
    short_to_full: Dict[str, List[str]] = {}
    for lean_file in sorted(fm_dir.rglob("*.lean")):
        if not lean_file.is_file():
            continue
        try:
            text = lean_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        _, items = _parse_lean_items(text)
        for item in items:
            if item.kind != "decl" or item.decl is None or not item.decl.full_name:
                continue
            fn = item.decl.full_name
            if fn in full_names:
                continue
            full_names.add(fn)
            short = fn.rsplit(".", 1)[-1]
            short_to_full.setdefault(short, []).append(fn)
    return full_names, short_to_full


def _extract_opened_namespaces(items: Sequence[_Item]) -> Set[str]:
    opened: Set[str] = set()
    for item in items:
        texts = [item.blanked] if item.kind == "cmd" else [blank_comments(p) for p in item.scoped_prefixes]
        for txt in texts:
            m = _OPEN_RE.match(txt)
            if not m:
                continue
            body = re.sub(r"\bin\s*$", "", m.group(1)).strip()
            for tok in body.split():
                if tok in {"scoped", "hiding", "renaming", "to"} or tok.startswith("("):
                    if tok in {"hiding", "renaming"}:
                        break
                    continue
                opened.add(tok)
    return opened


def find_for_mathlib_refs(
    items: Sequence[_Item],
    local_names: Set[str],
    fc_root: Union[str, Path],
) -> List[str]:
    """Identify references to `FormalConjecturesForMathlib` symbols inside `items`."""
    full_names, short_to_full = scan_for_mathlib_symbols(fc_root)
    if not full_names:
        return []

    opened = _extract_opened_namespaces(items)
    combined_blank = "\n".join(
        item.blanked for item in items if item.kind == "decl"
    )
    if not combined_blank:
        return []

    refs: Set[str] = set()
    # 1. Dotted identifiers (e.g., `Nat.Full`, `Hypergraph.linearIndependenceNumber`)
    for dotted in re.findall(r"[A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)+", combined_blank):
        if dotted in full_names and dotted not in local_names:
            refs.add(dotted)

    # 2. Dot-notation method calls (e.g., `A.upperDensity`, `{...}.HasDensity`)
    for m in re.finditer(r"(?<=[A-Za-z0-9_')\}\]])\.([A-Za-z_][A-Za-z0-9_']*)", combined_blank):
        method = m.group(1)
        if method in _GENERIC_DOT_NAMES or method in _LEAN_BUILTINS:
            continue
        for cand in short_to_full.get(method, []):
            if cand not in local_names:
                refs.add(cand)

    # 3. Bare identifiers (either root-defined, `open`-qualified, or unambiguous ForMathlib symbol)
    for ident in re.findall(r"(?<![A-Za-z0-9_.'])\b([A-Za-z_][A-Za-z0-9_']*)\b", combined_blank):
        if ident in local_names or ident in _LEAN_BUILTINS:
            continue
        if ident in full_names:
            refs.add(ident)
            continue
        matched_via_open = False
        for ns in opened:
            qual = f"{ns}.{ident}"
            if qual in full_names and qual not in local_names:
                refs.add(qual)
                matched_via_open = True
        if matched_via_open:
            continue
        cands = short_to_full.get(ident, [])
        if len(cands) == 1 and (ident[0].isupper() or len(ident) >= 4) and ident not in _GENERIC_DOT_NAMES:
            if cands[0] not in local_names:
                refs.add(cands[0])

    return sorted(refs)


# --------------------------------------------------------------------------- filtering & codegen

def _ident_tokens(blank_text: str) -> Set[str]:
    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*", blank_text))
    for tok in list(tokens):
        if "." in tok:
            tokens.add(tok.rsplit(".", 1)[-1])
    return tokens


def _filter_items(items: Sequence[_Item], theorem: str) -> Tuple[List[_Item], List[ExtractedDecl]]:
    """Keep `theorem` (and transitively referenced local defs) plus enclosing scopes."""
    all_decls = [it.decl for it in items if it.kind == "decl" and it.decl is not None]
    matched_theorems = [
        d for d in all_decls
        if d.kind in _THEOREM_KINDS and (d.full_name == theorem or d.name == theorem)
    ]
    if not matched_theorems:
        raise ValueError(f"theorem {theorem!r} not found")

    keep_full_names: Set[str] = {d.full_name for d in matched_theorems}

    # Transitively include helper non-theorem definitions referenced by kept declarations.
    helper_items = [
        it for it in items
        if it.kind == "decl" and it.decl is not None and it.decl.kind not in _THEOREM_KINDS
    ]
    decl_by_key: Dict[str, _Item] = {}
    for it in items:
        if it.kind == "decl" and it.decl is not None:
            decl_by_key[it.decl.full_name] = it

    frontier = list(keep_full_names)
    while frontier:
        cur = frontier.pop()
        cur_item = decl_by_key.get(cur)
        if cur_item is None:
            continue
        toks = _ident_tokens(cur_item.blanked)
        for h_it in helper_items:
            assert h_it.decl is not None
            h_fn = h_it.decl.full_name
            if h_fn in keep_full_names:
                continue
            if h_it.decl.name in toks or h_fn in toks:
                keep_full_names.add(h_fn)
                frontier.append(h_fn)

    kept_raw: List[_Item] = []
    for it in items:
        if it.kind == "decl":
            if it.decl is not None and it.decl.full_name in keep_full_names:
                kept_raw.append(it)
        else:
            kept_raw.append(it)

    return _prune_empty_scopes(kept_raw), matched_theorems


def _prune_empty_scopes(items: Sequence[_Item]) -> List[_Item]:
    """Remove `namespace`/`section` blocks that contain no declarations."""
    keep_mask = [True] * len(items)
    stack: List[Tuple[int, bool]] = []  # (open_idx, has_decl)
    for i, it in enumerate(items):
        if it.kind in ("ns_open", "sec_open"):
            stack.append((i, False))
        elif it.kind in ("ns_close", "sec_close"):
            if stack:
                open_idx, has_decl = stack.pop()
                if not has_decl:
                    for j in range(open_idx, i + 1):
                        keep_mask[j] = False
                elif stack:
                    top_idx, _ = stack[-1]
                    stack[-1] = (top_idx, True)
        elif it.kind == "decl":
            if stack:
                top_idx, _ = stack[-1]
                stack[-1] = (top_idx, True)
    return [it for i, it in enumerate(items) if keep_mask[i]]


def suggest_imports(items: Sequence[_Item], preserved_imports: Sequence[str]) -> List[str]:
    """Suggest minimal Mathlib imports from code (excluding comments/strings)."""
    code = "\n".join(
        it.blanked for it in items
        if it.kind in ("decl", "cmd")
    )
    for it in items:
        if it.scoped_prefixes:
            code += "\n" + "\n".join(blank_comments(p) for p in it.scoped_prefixes)

    imports: List[str] = []
    for mod in preserved_imports:
        if mod not in imports:
            imports.append(mod)
    for pattern, mod in IMPORT_RULES:
        if pattern.search(code) and mod not in imports:
            imports.append(mod)
    if not imports:
        imports.append("Mathlib")
    return imports


def _render_lean_file(
    items: Sequence[_Item],
    imports: Sequence[str],
    title: str,
    source_name: str,
    is_solution: bool,
    notes: Sequence[str],
) -> str:
    lines: List[str] = ["module", ""]
    for mod in imports:
        lines.append(f"public import {mod}")
    if is_solution:
        lines.append("-- public import <YourLib>  -- TODO: import your proof library module")
    lines += [
        "",
        "@[expose] public section",
        "",
        "/-!",
        f"# {title} ({'solution' if is_solution else 'statement'})",
        "",
        f"Extracted from `{source_name}` by `palomar-kit extract-fc`.",
        "-/",
    ]
    for note in notes:
        lines.append(f"-- NOTE: {note}")

    body_lines: List[str] = []
    open_scopes: List[Tuple[str, str]] = []

    for it in items:
        if it.kind in ("ns_open", "sec_open"):
            open_scopes.append((it.kind, it.scope_name))
            body_lines.append("")
            body_lines.append(it.text)
        elif it.kind in ("ns_close", "sec_close"):
            if open_scopes:
                open_scopes.pop()
            body_lines.append("")
            body_lines.append(it.text)
        elif it.kind == "cmd":
            body_lines.append("")
            body_lines.append(it.text)
        elif it.kind == "decl" and it.decl is not None:
            body_lines.append("")
            for sc in it.scoped_prefixes:
                body_lines.append(sc)
            if it.doc:
                body_lines.append(it.doc)
            if it.decl.kind in _THEOREM_KINDS:
                if is_solution or not it.decl.has_sorry:
                    body_lines.append(_stub_theorem_statement(it.text, it.blanked))
                else:
                    body_lines.append(it.text)
            else:
                body_lines.append(it.text)

    # Close any scopes left open
    while open_scopes:
        kind, sname = open_scopes.pop()
        body_lines.append("")
        body_lines.append(f"end {sname}" if sname else "end")

    text = "\n".join(lines) + "\n" + "\n".join(body_lines).lstrip("\n")
    return text.rstrip() + "\n"


# --------------------------------------------------------------------------- public API

def extract_fc_file(
    path: Union[str, Path],
    theorem: Optional[str] = None,
    fc_root: Optional[Union[str, Path]] = None,
) -> ExtractResult:
    """Extract a Palomar `Challenge.lean`, `Solution.lean` stub, and `comparator.json` from `path`."""
    src_path = Path(path)
    text = src_path.read_text(encoding="utf-8")
    preserved_imports, all_items = _parse_lean_items(text)

    if theorem is not None:
        kept_items, reported_decls = _filter_items(all_items, theorem)
    else:
        kept_items = all_items
        reported_decls = [it.decl for it in kept_items if it.kind == "decl" and it.decl is not None]

    # All declarations that remain in the generated files (including helper defs)
    emitted_decls = [it.decl for it in kept_items if it.kind == "decl" and it.decl is not None]
    local_names = {d.name for d in emitted_decls} | {d.full_name for d in emitted_decls}

    for_mathlib_refs: List[str] = []
    if fc_root is not None:
        for_mathlib_refs = find_for_mathlib_refs(kept_items, local_names, fc_root)

    imports = suggest_imports(kept_items, preserved_imports)

    custom_defs = [d.full_name for d in emitted_decls if d.kind in _CUSTOM_DEF_KINDS]
    notes: List[str] = []
    if custom_defs:
        notes.append(
            "Custom local definitions remain (" + ", ".join(custom_defs) +
            "); restate verbatim in Solution.lean and verify imports."
        )
    if for_mathlib_refs:
        notes.append(
            "References FormalConjecturesForMathlib symbols (" + ", ".join(for_mathlib_refs) +
            "); inline or import definitions before building."
        )

    theorem_names = [
        d.full_name for d in emitted_decls if d.kind in _THEOREM_KINDS and d.full_name
    ]
    def_holes = [
        d.full_name for d in emitted_decls
        if d.kind in _CUSTOM_DEF_KINDS and d.has_sorry and d.full_name
    ]
    comparator_json: Dict[str, Any] = {
        "challenge_module": "Challenge",
        "solution_module": "Solution",
        "theorem_names": theorem_names,
        "definition_names": def_holes,
        "permitted_axioms": list(STANDARD_AXIOMS),
    }
    # Preserve canonical order from Palomar spec: propext, Quot.sound, Classical.choice
    comparator_json["permitted_axioms"] = ["propext", "Quot.sound", "Classical.choice"]

    title = (
        emitted_decls[0].namespace
        if emitted_decls and emitted_decls[0].namespace
        else src_path.stem
    )
    challenge_lean = _render_lean_file(
        kept_items, imports, title, src_path.name, is_solution=False, notes=notes
    )
    solution_stub = _render_lean_file(
        kept_items, imports, title, src_path.name, is_solution=True, notes=notes
    )

    return ExtractResult(
        source_path=src_path,
        declarations=reported_decls,
        for_mathlib_refs=for_mathlib_refs,
        suggested_imports=imports,
        challenge_lean=challenge_lean,
        solution_stub=solution_stub,
        comparator_json=comparator_json,
        notes=notes,
    )


def write_extract_outputs(
    result: ExtractResult,
    out_dir: Union[str, Path],
) -> Tuple[Path, Path, Path]:
    """Write `Challenge.lean`, `Solution.lean`, and `comparator.json` into `out_dir`."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    challenge_path = out / "Challenge.lean"
    solution_path = out / "Solution.lean"
    comparator_path = out / "comparator.json"
    challenge_path.write_text(result.challenge_lean, encoding="utf-8")
    solution_path.write_text(result.solution_stub, encoding="utf-8")
    comparator_path.write_text(
        json.dumps(result.comparator_json, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return challenge_path, solution_path, comparator_path


# --------------------------------------------------------------------------- CLI wiring helper

def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register the `extract-fc` subcommand on an argparse subparsers action."""
    p = subparsers.add_parser(
        "extract-fc",
        help="extract Challenge.lean, Solution.lean, and comparator.json from a formal-conjectures file",
    )
    p.add_argument("source", help="path to formal-conjectures .lean file")
    p.add_argument("--theorem", help="extract only this theorem (short or qualified name)")
    p.add_argument(
        "--fc-root",
        help="path to formal-conjectures root (scans FormalConjecturesForMathlib/)",
    )
    p.add_argument("-o", "--output", default=".", help="output directory (default: .)")
    p.add_argument("--json", action="store_true", help="print extraction summary as JSON")
    p.add_argument("--dry-run", action="store_true", help="print summary without writing files")
    p.set_defaults(func=cmd_extract_fc)
    return p


def cmd_extract_fc(args: argparse.Namespace) -> int:
    """CLI handler for `palomar-kit extract-fc`."""
    try:
        result = extract_fc_file(
            Path(args.source),
            theorem=args.theorem,
            fc_root=Path(args.fc_root) if args.fc_root else None,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not args.dry_run:
        write_extract_outputs(result, Path(args.output))

    if getattr(args, "json", False):
        payload = {
            "source_path": str(result.source_path),
            "declarations": [
                {
                    "name": d.name,
                    "full_name": d.full_name,
                    "kind": d.kind,
                    "namespace": d.namespace,
                    "attributes": d.attributes,
                    "has_sorry": d.has_sorry,
                }
                for d in result.declarations
            ],
            "for_mathlib_refs": result.for_mathlib_refs,
            "suggested_imports": result.suggested_imports,
            "comparator_json": result.comparator_json,
            "notes": result.notes,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"extracted {len(result.declarations)} declaration(s) from {result.source_path}")
    print(f"  theorem_names: {', '.join(result.comparator_json['theorem_names']) or '(none)'}")
    print(f"  suggested_imports: {', '.join(result.suggested_imports)}")
    if result.for_mathlib_refs:
        print(f"  for_mathlib_refs: {', '.join(result.for_mathlib_refs)}")
    for note in result.notes:
        print(f"  note: {note}")
    if not args.dry_run:
        out = Path(args.output)
        print(f"  wrote {out / 'Challenge.lean'}, {out / 'Solution.lean'}, {out / 'comparator.json'}")
    return 0
