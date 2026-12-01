"""Static checks that mirror Palomar's mechanical intake rules (no Lean needed).

Rules follow PalomarRegistry/PalomarPolicy CONTRIBUTING.md and the source scanner in
PalomarRegistry/PalomarTemplate `scripts/check-lean-sources.py` (Apache-2.0).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import PALOMAR_MIN_TOOLCHAIN, tomlmini, yamlmini
from .ui import Result
from .util import parse_toolchain, physical_lines, toolchain_at_least

MAX_LINES = 10_000
CHALLENGE_MAX_LINES = 1_000
CHALLENGE_MAX_BYTES = 100 * 1024
CHALLENGE_WARN_LINES = 300
CHALLENGE_WARN_BYTES = 32 * 1024
ALLOWED_AXIOMS = {"propext", "Quot.sound", "Classical.choice"}
COMPARATOR_KEYS = {"challenge_module", "solution_module", "theorem_names", "permitted_axioms"}
COMPARATOR_OPTIONAL = {"definition_names", "enable_nanoda"}
SOURCE_RELATIONSHIPS = {"formalizes", "adapts", "independently-proves", "background", "other"}
SUBSTANTIVE = {"formalizes", "adapts", "independently-proves"}
RELATED_RELATIONSHIPS = {"builds-on", "adapts", "independent", "supersedes", "other"}
AUTOMATION_METHODS = {"manual", "copilot", "agent", "autonomous", "other"}
ENDORSEMENTS = {"participated", "endorsed", "no-response", "not-contacted", "declined", "n/a", "other"}
SENTINEL = re.compile(r"\ATEMPLATE(?::|\Z)")
LEAN_NAME = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_'!?]*|«[^«»]*»)(?:\.(?:[A-Za-z_][A-Za-z0-9_'!?]*|«[^«»]*»|[0-9]+))*$")
ARXIV = re.compile(r"^[a-z\-]+(\.[A-Z]{2})?$")
MSC = re.compile(r"^[0-9]{2}[A-Z\-][0-9]{2}$|^[0-9]{2}[A-Z]xx$|^[0-9]{2}-[0-9]{2}$|^[0-9]{2}-XX$")

# -------------------------------------------------------------------- module headers

_COMMENT_MARKER = re.compile(r"/-|-/")
_ID_LETTER_LIKE = (
    r"α-κμ-ωΑ-ΟΡ-΢Τ-Ω"
    r"ϊ-ϻἀ-῾℀-⅏\U0001d49c-\U0001d59f"
    r"À-ÖØ-öø-ſ"
)
_ID_FIRST = rf"A-Za-z_{_ID_LETTER_LIKE}"
_ID_REST = rf"{_ID_FIRST}0-9'!?₀-₉ₐ-ₜᵢ-ᵪⱼ"
_IDENTIFIER_CONTINUATION = re.compile(rf"[{_ID_REST}]|\.[{_ID_FIRST}«]")


def has_module_header(text: str) -> bool:
    """True if the first command of `text` is the `module` keyword (comments allowed before it)."""
    index = 0
    while index < len(text):
        if text[index] in " \r\n":
            index += 1
        elif text.startswith("--", index):
            end = text.find("\n", index + 2)
            index = len(text) if end < 0 else end + 1
        elif text.startswith("/-", index) and not text.startswith(("/--", "/-!"), index):
            index += 3
            depth = 1
            while depth:
                marker = _COMMENT_MARKER.search(text, index)
                if marker is None:
                    break
                depth += 1 if marker.group() == "/-" else -1
                index = marker.end()
            if depth:
                return False
        else:
            return text.startswith("module", index) and (
                _IDENTIFIER_CONTINUATION.match(text, index + 6) is None)
    return False


def lean_source_files(root: Path) -> List[Path]:
    """All `.lean` paths under `root`, skipping `.git`/`.lake`, without following symlinks."""
    files = []
    for directory, subdirectories, names in os.walk(root, followlinks=False):
        subdirectories[:] = sorted(
            name for name in subdirectories
            if name not in {".git", ".lake"} and not (Path(directory) / name).is_symlink())
        for name in sorted(names):
            path = Path(directory) / name
            if name.endswith(".lean") and (path.is_symlink() or path.is_file()):
                files.append(path)
    return files


def check_sources(root: Path, challenge_module: str = "Challenge") -> Result:
    problems: List[str] = []
    warnings: List[str] = []
    files = lean_source_files(root)
    challenge_rel = Path(*challenge_module.split(".")).with_suffix(".lean")
    for path in files:
        rel = path.relative_to(root)
        if path.is_symlink():
            problems.append(f"{rel}: must be a regular Lean file, not a symbolic link")
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: source is not valid UTF-8")
            continue
        if path.name != "lakefile.lean" and not has_module_header(text):
            problems.append(f"{rel}: must start with the `module` header keyword")
        lines = physical_lines(text)
        if lines > MAX_LINES:
            problems.append(f"{rel}: {lines} lines exceeds the 10,000-line limit")
        if rel == challenge_rel:
            if lines > CHALLENGE_MAX_LINES:
                problems.append(f"{rel}: {lines} lines exceeds the Challenge limit of 1,000")
            if len(raw) > CHALLENGE_MAX_BYTES:
                problems.append(f"{rel}: {len(raw)} bytes exceeds the Challenge limit of 100 KiB")
            if lines > CHALLENGE_WARN_LINES or len(raw) > CHALLENGE_WARN_BYTES:
                warnings.append(f"{rel}: over 300 lines or 32 KiB draws a mechanical warning")
    if not (root / challenge_rel).is_file():
        problems.append(f"{challenge_rel}: Challenge module file not found")
    if problems:
        return Result("Lean sources", "fail", f"{len(problems)} problem(s) in {len(files)} files",
                      problems + warnings)
    status = "warn" if warnings else "pass"
    return Result("Lean sources", status,
                  f"{len(files)} files: module headers and line limits OK", warnings)


# -------------------------------------------------------------------- comparator.json

def load_comparator(root: Path, path: str = "comparator.json") -> Dict[str, Any]:
    return json.loads((root / path).read_text(encoding="utf-8"))


def check_comparator(root: Path, path: str = "comparator.json") -> Result:
    file = root / path
    if not file.is_file():
        return Result("comparator.json", "fail", f"{path} not found")
    if file.stat().st_size > 1024 * 1024:
        return Result("comparator.json", "fail", "larger than 1 MiB")
    try:
        cfg = json.loads(file.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        return Result("comparator.json", "fail", f"invalid JSON: {exc}")
    problems: List[str] = []
    if not isinstance(cfg, dict):
        return Result("comparator.json", "fail", "must contain one JSON object")
    missing = COMPARATOR_KEYS - cfg.keys()
    extra = cfg.keys() - COMPARATOR_KEYS - COMPARATOR_OPTIONAL
    if missing:
        problems.append(f"missing required keys: {', '.join(sorted(missing))}")
    if extra:
        problems.append(f"keys not accepted by Palomar: {', '.join(sorted(extra))}")
    for key in ("challenge_module", "solution_module"):
        value = cfg.get(key)
        if not isinstance(value, str) or not LEAN_NAME.match(value):
            problems.append(f"{key} must be a dotted Lean module name")
    if cfg.get("challenge_module") == cfg.get("solution_module"):
        problems.append("challenge_module and solution_module must differ")
    names = cfg.get("theorem_names")
    if not isinstance(names, list) or not names:
        problems.append("theorem_names must be a nonempty array")
    for key in ("theorem_names", "definition_names"):
        for item in cfg.get(key, []) or []:
            if not isinstance(item, str) or not item or not LEAN_NAME.match(item):
                problems.append(f"{key}: {item!r} is not a Lean declaration name")
    axioms = cfg.get("permitted_axioms")
    if not isinstance(axioms, list) or not set(axioms) <= ALLOWED_AXIOMS:
        problems.append("permitted_axioms may only contain propext, Quot.sound, Classical.choice")
    for key in ("challenge_module", "solution_module"):
        value = cfg.get(key)
        if isinstance(value, str) and LEAN_NAME.match(value):
            module_file = root / Path(*value.split(".")).with_suffix(".lean")
            if not module_file.is_file():
                problems.append(f"{key}: {module_file.relative_to(root)} does not exist")
    if problems:
        return Result("comparator.json", "fail", f"{len(problems)} problem(s)", problems)
    details = [f"theorems: {', '.join(cfg['theorem_names'])}"]
    if cfg.get("definition_names"):
        details.append(f"definition holes: {', '.join(cfg['definition_names'])} "
                       "(explain them in the metadata)")
    return Result("comparator.json", "pass",
                  f"{len(cfg['theorem_names'])} theorem(s), axioms ⊆ standard three", details)


# -------------------------------------------------------------------- toolchain / Lake

def mathlib_toolchain(root: Path) -> Optional[str]:
    path = root / ".lake" / "packages" / "mathlib" / "lean-toolchain"
    return path.read_text().strip() if path.is_file() else None


def check_project(root: Path, minimum: str = PALOMAR_MIN_TOOLCHAIN) -> List[Result]:
    results: List[Result] = []
    tc_file = root / "lean-toolchain"
    if not tc_file.is_file():
        return [Result("toolchain", "fail", "lean-toolchain not found")]
    toolchain = tc_file.read_text().strip()
    if not toolchain.startswith("leanprover/lean4:") or parse_toolchain(toolchain) is None:
        results.append(Result("toolchain", "fail", f"{toolchain!r} is not `leanprover/lean4:<release>`"))
    elif not toolchain_at_least(toolchain, minimum):
        results.append(Result("toolchain", "fail", f"{toolchain} is older than Palomar's minimum {minimum}"))
    else:
        results.append(Result("toolchain", "pass", f"{toolchain} ≥ {minimum}"))

    lakefiles = [p for p in ("lakefile.toml", "lakefile.lean") if (root / p).is_file()]
    if len(lakefiles) != 1:
        results.append(Result("Lake configuration", "fail",
                              "the root must contain exactly one of lakefile.toml and lakefile.lean"))
    else:
        problems = []
        lakefile = root / lakefiles[0]
        if lakefile.stat().st_size > 1024 * 1024:
            problems.append(f"{lakefiles[0]} is larger than 1 MiB")
        if lakefiles[0] == "lakefile.toml":
            try:
                tomlmini.loads(lakefile.read_text(encoding="utf-8"))
            except (ValueError, json.JSONDecodeError) as exc:
                problems.append(f"lakefile.toml does not parse: {exc}")
        manifest = root / "lake-manifest.json"
        if not manifest.is_file():
            if lakefiles[0] == "lakefile.lean":
                problems.append("lake-manifest.json is mandatory for a lakefile.lean project")
            else:
                problems.append("commit lake-manifest.json (Comparator resolves dependencies from it)")
        results.append(Result("Lake configuration", "fail" if problems else "pass",
                              "; ".join(problems) if problems else f"{lakefiles[0]} + lake-manifest.json",
                              []))

    mathlib_tc = mathlib_toolchain(root)
    if mathlib_tc is None:
        results.append(Result("Mathlib alignment", "skip",
                              "no .lake/packages/mathlib checkout (run `lake update` or init --mathlib-from)"))
    elif parse_toolchain(mathlib_tc) != parse_toolchain(toolchain):
        results.append(Result("Mathlib alignment", "fail",
                              f"project {toolchain} but Mathlib needs {mathlib_tc} (Palomar requires an exact match)"))
    else:
        built = (root / ".lake/packages/mathlib/.lake/build/lib/lean/Mathlib.olean").is_file()
        results.append(Result("Mathlib alignment", "pass" if built else "warn",
                              f"Mathlib toolchain {mathlib_tc}" + ("" if built else "; Mathlib is not built yet")))
    return results


# -------------------------------------------------------------------- formalization.yaml

def _walk_strings(value: Any, path: str = "$") -> Iterable:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_strings(item, f"{path}[{index}]")
    else:
        yield path, value


def is_sentinel(value: Any) -> bool:
    return isinstance(value, str) and bool(SENTINEL.match(value))


def check_metadata(root: Path, path: str = "formalization.yaml",
                   comparator: Optional[Dict[str, Any]] = None) -> Result:
    file = root / path
    if not file.is_file():
        return Result("formalization.yaml", "fail", f"{path} not found")
    try:
        doc = yamlmini.loads(file.read_text(encoding="utf-8"))
    except yamlmini.YamlError as exc:
        return Result("formalization.yaml", "fail", f"cannot parse: {exc}")
    if not isinstance(doc, dict):
        return Result("formalization.yaml", "fail", "top level must be a mapping")
    problems: List[str] = []
    warnings: List[str] = []
    sentinels = [p for p, v in _walk_strings(doc) if isinstance(v, str) and SENTINEL.match(v)]
    if sentinels:
        problems.append(f"{len(sentinels)} TEMPLATE value(s) left: " + ", ".join(sentinels[:8])
                        + (" …" if len(sentinels) > 8 else ""))

    def need(obj: Any, key: str, where: str, kind=None) -> Any:
        if not isinstance(obj, dict) or key not in obj or obj[key] in (None, "", []):
            problems.append(f"{where}.{key} is required")
            return None
        if kind is not None and not isinstance(obj[key], kind):
            problems.append(f"{where}.{key} has the wrong type")
            return None
        return obj[key]

    if doc.get("version") != "v0.4":
        problems.append('version must be "v0.4"')
    project = need(doc, "project", "$", dict) or {}
    for key in ("name", "description"):
        need(project, key, "project", str)
    for key in ("authors", "responsible_maintainers"):
        people = need(project, key, "project", list) or []
        for person in people:
            if not (isinstance(person, str) and person) and not (isinstance(person, dict) and person.get("name")):
                problems.append(f"project.{key}: every entry needs a name")
    license_id = need(project, "license", "project", str)
    license_file = root / "LICENSE"
    if license_id and license_file.is_file():
        text = license_file.read_text(errors="replace")
        if "Apache License" in text and "Version 2.0" in text and license_id != "Apache-2.0":
            problems.append("project.license does not match the Apache-2.0 LICENSE file")

    classification = need(doc, "classification", "$", dict) or {}
    arxiv = need(classification, "arxiv", "classification", list) or []
    msc = need(classification, "msc2020", "classification", list) or []
    arxiv = [a for a in arxiv if not is_sentinel(a)]
    msc = [m for m in msc if not is_sentinel(m)]
    if arxiv and not (1 <= len(arxiv) <= 2 and all(isinstance(a, str) and ARXIV.match(a) for a in arxiv)):
        problems.append("classification.arxiv needs 1–2 identifiers such as math.CO")
    if msc and not (1 <= len(msc) <= 8 and all(isinstance(m, str) and MSC.match(m) for m in msc)):
        problems.append("classification.msc2020 needs 1–8 five-character codes such as 05C35")

    sources = need(doc, "sources", "$", list) or []
    original = [s for s in sources if isinstance(s, dict) and s.get("type") == "original-proof"]
    for index, source in enumerate(sources):
        where = f"sources[{index}]"
        if not isinstance(source, dict):
            problems.append(f"{where} must be a mapping")
            continue
        need(source, "title", where, str)
        rel = need(source, "relationship", where, str)
        if rel and not is_sentinel(rel) and rel not in SOURCE_RELATIONSHIPS:
            problems.append(f"{where}.relationship {rel!r} is not one of {sorted(SOURCE_RELATIONSHIPS)}")
        endorsement = source.get("author_endorsement")
        if endorsement and not is_sentinel(endorsement) and endorsement not in ENDORSEMENTS:
            problems.append(f"{where}.author_endorsement {endorsement!r} is not recognised")
    if original:
        if len(original) > 1 or original[0].get("relationship") != "other":
            problems.append("an original-proof source must be unique and use relationship: other")
        if any(s.get("relationship") in SUBSTANTIVE for s in sources if isinstance(s, dict)):
            problems.append("with an original-proof source, other sources must be background or other")
    elif sources and not any(isinstance(s, dict) and (s.get("relationship") in SUBSTANTIVE
                                                      or is_sentinel(s.get("relationship")))
                             for s in sources):
        problems.append("give a source a formalizes, adapts or independently-proves relationship "
                        "(or declare type: original-proof)")
    for index, related in enumerate(doc.get("related_formalizations") or []):
        rel = related.get("relationship") if isinstance(related, dict) else None
        if rel not in RELATED_RELATIONSHIPS and not is_sentinel(rel):
            problems.append(f"related_formalizations[{index}].relationship must be one of "
                            f"{sorted(RELATED_RELATIONSHIPS)}")

    status = need(doc, "status", "$", dict) or {}
    need(status, "scope", "status", str)
    for key in ("sorry_count", "sorry_in_definitions"):
        value = status.get(key)
        if is_sentinel(value):
            continue
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append(f"status.{key} must be an unquoted nonnegative integer")
    if "axioms" not in status or not isinstance(status.get("axioms"), list):
        problems.append("status.axioms must be a list (use [] for none)")

    automation = need(doc, "automation", "$", dict) or {}
    for index, method in enumerate(need(automation, "methods", "automation", list) or []):
        if not isinstance(method, dict) or (method.get("method") not in AUTOMATION_METHODS
                                            and not is_sentinel(method.get("method"))):
            problems.append(f"automation.methods[{index}].method must be one of {sorted(AUTOMATION_METHODS)}")
    fidelity = need(doc, "fidelity", "$", dict) or {}
    need(fidelity, "divergences", "fidelity", str)
    review = need(doc, "review", "$", dict) or {}
    need(review, "status", "review", str)

    alignment = need(doc, "alignment", "$", dict) or {}
    statements = need(alignment, "statements", "alignment", list) or []
    aligned = {s.get("lean") for s in statements if isinstance(s, dict)}
    if comparator and not any(is_sentinel(a) for a in aligned):
        for name in comparator.get("theorem_names", []):
            if name not in aligned:
                warnings.append(f"alignment.statements does not mention compared theorem {name}")
    if problems:
        return Result("formalization.yaml", "fail", f"{len(problems)} problem(s)", problems + warnings)
    return Result("formalization.yaml", "warn" if warnings else "pass",
                  "v0.4 required fields, enumerations and no TEMPLATE values", warnings)


# -------------------------------------------------------------------- workflows

def check_workflows(root: Path) -> Result:
    workflows = root / ".github" / "workflows"
    texts = {p.name: p.read_text(errors="replace") for p in sorted(workflows.glob("*.y*ml"))} \
        if workflows.is_dir() else {}
    preflight = [name for name, text in texts.items()
                 if "PalomarRegistry/PalomarSubmission/.github/workflows/submission.yml" in text]
    if not preflight:
        return Result("Palomar preflight workflow", "warn",
                      "no workflow calls PalomarSubmission's submission.yml (Palomar requires a passing preflight)")
    text = texts[preflight[0]]
    problems = []
    uses = re.search(r"submission\.yml@([0-9a-fA-F]+)", text)
    pinned = re.search(r"pipeline_commit:\s*([0-9a-fA-F]+)", text)
    if not uses or not re.fullmatch(r"[0-9a-f]{40}", uses.group(1)):
        problems.append("pin `uses:` to a full 40-character PalomarSubmission commit")
    if not pinned or not uses or pinned.group(1) != uses.group(1):
        problems.append("pipeline_commit must equal the commit in `uses:`")
    request = re.search(r"request_id:\s*['\"]?([^\s'\"]+)", text)
    if not request or not re.fullmatch(r"[a-z0-9]{12}", request.group(1)):
        problems.append("request_id must be exactly 12 lowercase letters or digits")
    if "mode: full" not in text:
        problems.append("use `mode: full`")
    if "comparator_config_path" not in text or "authorization_relationship" not in text:
        problems.append("options must declare comparator_config_path and authorization_relationship")
    if problems:
        return Result("Palomar preflight workflow", "fail", preflight[0], problems)
    return Result("Palomar preflight workflow", "pass", f"{preflight[0]} pinned to {uses.group(1)[:12]}")


def static_checks(root: Path, comparator_path: str = "comparator.json",
                  metadata_path: str = "formalization.yaml") -> List[Result]:
    results = [check_comparator(root, comparator_path)]
    cfg = None
    challenge = "Challenge"
    try:
        cfg = load_comparator(root, comparator_path)
        challenge = cfg.get("challenge_module", challenge)
    except (OSError, ValueError):
        pass
    results.insert(0, check_sources(root, challenge))
    results += check_project(root)
    results.append(check_metadata(root, metadata_path, cfg))
    results.append(check_workflows(root))
    return results
