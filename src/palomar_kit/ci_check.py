"""CI-focused verification (`palomar-kit ci-check`) and GitHub Actions reporting.

Reuses static checks from `checks.py` and serial Lean execution from `leanrun.py`,
adding proof-hygiene scanning (sorry/admit/native_decide/axiom outside Challenge.lean),
secret/private-email scanning, GitHub Actions workflow annotations, and Markdown
`$GITHUB_STEP_SUMMARY` tables.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import STANDARD_AXIOMS, checks, leanrun
from .ui import Result
from .util import low_memory_machine

Log = Callable[[str], None]


def _quiet(_: str) -> None:
    pass


# -------------------------------------------------------------------- annotations

def _escape_property(value: str) -> str:
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _escape_message(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


@dataclass
class Annotation:
    """One GitHub Actions workflow annotation."""

    level: str  # "error" | "warning"
    message: str
    file: Optional[str] = None
    line: Optional[int] = None
    check: Optional[str] = None

    def to_github_command(self) -> str:
        props: List[str] = []
        if self.file:
            props.append(f"file={_escape_property(self.file)}")
        if self.line is not None:
            props.append(f"line={self.line}")
        header = f"::{self.level}"
        if props:
            header += " " + ",".join(props)
        msg = f"[{self.check}] {self.message}" if self.check else self.message
        return f"{header}::{_escape_message(msg)}"

    def to_dict(self) -> Dict[str, object]:
        data: Dict[str, object] = {"level": self.level, "message": self.message}
        if self.file is not None:
            data["file"] = self.file
        if self.line is not None:
            data["line"] = self.line
        if self.check is not None:
            data["check"] = self.check
        return data


# -------------------------------------------------------------------- Lean comment/string stripper

def strip_lean_comments_and_strings(text: str) -> str:
    """Replace Lean comments and string literals with spaces while preserving line numbers."""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # Line comment: -- ...
        if ch == "-" and i + 1 < n and text[i + 1] == "-":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        # Nested block comment: /- ... -/ (including /-- and /-!)
        if ch == "/" and i + 1 < n and text[i + 1] == "-":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "-":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif text[i] == "-" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                elif text[i] == "\n":
                    out.append("\n")
                    i += 1
                else:
                    out.append(" ")
                    i += 1
            continue
        # Lean 4 raw string literal: r#"..."#, r##"..."##, etc.
        if ch == "r" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            j = i + 1
            while j < n and text[j] == "#":
                j += 1
            hashes = j - (i + 1)
            if hashes > 0 and j < n and text[j] == '"':
                closer = '"' + "#" * hashes
                end = text.find(closer, j + 1)
                if end == -1:
                    end = n
                else:
                    end += len(closer)
                for k in range(i, end):
                    out.append("\n" if text[k] == "\n" else " ")
                i = end
                continue
        # Standard double-quoted string literal: "..."
        if ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    out.append(" ")
                    out.append("\n" if text[i + 1] == "\n" else " ")
                    i += 2
                elif c == '"':
                    out.append(" ")
                    i += 1
                    break
                elif c == "\n":
                    out.append("\n")
                    i += 1
                else:
                    out.append(" ")
                    i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# -------------------------------------------------------------------- Lean proof hygiene scan

_FORBIDDEN_TOKEN_RE = re.compile(
    r"(?:^|[^A-Za-z0-9_'!?])(sorry|admit|native_decide)(?![A-Za-z0-9_'!?])"
)
_AXIOM_DECL_RE = re.compile(
    r"^\s*(?:(?:private|protected|noncomputable|unsafe|scoped|local|meta|public)\s+)*"
    r"axiom\s+"
)


def scan_lean_proof_hygiene(
    root: Path, challenge_module: str = "Challenge"
) -> Tuple[Result, List[Annotation]]:
    """Scan all non-Challenge `.lean` files for `sorry`, `admit`, `native_decide`, or `axiom `."""
    challenge_rel = Path(*challenge_module.split(".")).with_suffix(".lean")
    files = checks.lean_source_files(root)
    scanned = 0
    details: List[str] = []
    annotations: List[Annotation] = []

    for path in files:
        if path.is_symlink() or path.name == "lakefile.lean":
            continue
        rel = path.relative_to(root)
        if rel == challenge_rel:
            continue
        try:
            raw_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        scanned += 1
        cleaned = strip_lean_comments_and_strings(raw_text)
        rel_str = rel.as_posix()
        for lineno, line in enumerate(cleaned.splitlines(), start=1):
            seen_on_line = set()
            for match in _FORBIDDEN_TOKEN_RE.finditer(line):
                token = match.group(1)
                if token in seen_on_line:
                    continue
                seen_on_line.add(token)
                msg = f"forbidden `{token}` found in proof source"
                details.append(f"{rel_str}:{lineno}: {msg}")
                annotations.append(
                    Annotation("error", msg, file=rel_str, line=lineno, check="Lean proof hygiene")
                )
            if _AXIOM_DECL_RE.match(line):
                msg = "standalone `axiom` declaration found in proof source"
                details.append(f"{rel_str}:{lineno}: {msg}")
                annotations.append(
                    Annotation("error", msg, file=rel_str, line=lineno, check="Lean proof hygiene")
                )

    if details:
        result = Result(
            "Lean proof hygiene",
            "fail",
            f"{len(details)} issue(s) across {scanned} non-Challenge Lean file(s)",
            details,
        )
    else:
        result = Result(
            "Lean proof hygiene",
            "pass",
            f"{scanned} non-Challenge Lean file(s): no sorry, admit, native_decide or axiom",
        )
    return result, annotations


# -------------------------------------------------------------------- secrets & private email scan

_SKIP_DIRS = {
    ".git",
    ".lake",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "build",
    "dist",
    ".mypy_cache",
    ".pytest_cache",
}
_BINARY_EXTS = {
    ".olean",
    ".ilean",
    ".c",
    ".o",
    ".a",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".xz",
    ".wasm",
}
_MAX_SCAN_BYTES = 1024 * 1024

_TOKEN_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("GitHub personal access token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("API secret key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("private key header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    (
        "hardcoded secret assignment",
        re.compile(
            r"(?i)\b(?:api_key|apikey|access_token|secret_key|auth_token|private_token)\b"
            r"\s*[:=]\s*['\"][A-Za-z0-9_\-./+=]{16,}['\"]"
        ),
    ),
)

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-/])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?![A-Za-z0-9._%+-:])"
)
_SAFE_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "invalid",
    "test",
    "users.noreply.github.com",
    "noreply.github.com",
    "palomar-registry.org",
    "apache.org",
}
_IGNORED_LOCAL_SUFFIXES = (".yml", ".yaml", ".json", ".toml", ".lean", ".py", ".sh")


def _is_safe_email(local: str, domain: str) -> bool:
    d = domain.lower()
    if d in _SAFE_EMAIL_DOMAINS:
        return True
    if any(d.endswith("." + safe) for safe in _SAFE_EMAIL_DOMAINS):
        return True
    if "TEMPLATE" in local or "TEMPLATE" in domain:
        return True
    if local.lower().endswith(_IGNORED_LOCAL_SUFFIXES):
        return True
    return False


def _iter_text_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for directory, subdirectories, names in os.walk(root, followlinks=False):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if name not in _SKIP_DIRS and not (Path(directory) / name).is_symlink()
        )
        for name in sorted(names):
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() in _BINARY_EXTS:
                continue
            try:
                if path.stat().st_size > _MAX_SCAN_BYTES:
                    continue
            except OSError:
                continue
            files.append(path)
    return files


def scan_secrets_and_emails(root: Path) -> Tuple[Result, List[Annotation]]:
    """Scan repository text files for hardcoded tokens/keys (error) and private emails (warning)."""
    errors: List[str] = []
    warnings: List[str] = []
    annotations: List[Annotation] = []
    files = _iter_text_files(root)

    for path in files:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        rel_str = path.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pattern in _TOKEN_PATTERNS:
                if pattern.search(line):
                    msg = f"possible hardcoded {label} detected"
                    errors.append(f"{rel_str}:{lineno}: {msg}")
                    annotations.append(
                        Annotation("error", msg, file=rel_str, line=lineno, check="Secrets & privacy")
                    )
            for match in _EMAIL_RE.finditer(line):
                local, domain = match.group(1), match.group(2)
                if _is_safe_email(local, domain):
                    continue
                msg = f"hardcoded email address (*@{domain}) detected"
                warnings.append(f"{rel_str}:{lineno}: {msg}")
                annotations.append(
                    Annotation("warning", msg, file=rel_str, line=lineno, check="Secrets & privacy")
                )

    if errors:
        return (
            Result(
                "Secrets & privacy",
                "fail",
                f"{len(errors)} token/key issue(s), {len(warnings)} email warning(s)",
                errors + warnings,
            ),
            annotations,
        )
    if warnings:
        return (
            Result(
                "Secrets & privacy",
                "warn",
                f"{len(warnings)} hardcoded email warning(s) across {len(files)} files",
                warnings,
            ),
            annotations,
        )
    return (
        Result(
            "Secrets & privacy",
            "pass",
            f"{len(files)} text files: no hardcoded tokens or private emails",
        ),
        annotations,
    )


# -------------------------------------------------------------------- annotation & summary helpers

_FILE_LINE_DETAIL_RE = re.compile(r"^([^\s:]+\.[A-Za-z0-9]+):(\d+):\s*(.+)$")
_FILE_ONLY_DETAIL_RE = re.compile(r"^([^\s:]+\.[A-Za-z0-9]+):\s*(.+)$")
_CHECK_DEFAULT_FILES = {
    "comparator.json": "comparator.json",
    "formalization.yaml": "formalization.yaml",
    "toolchain": "lean-toolchain",
}


def annotations_from_result(result: Result) -> List[Annotation]:
    """Convert a failing or warning `ui.Result` into GitHub Actions annotations."""
    if result.status not in ("fail", "warn"):
        return []
    level = "error" if result.status == "fail" else "warning"
    default_file = _CHECK_DEFAULT_FILES.get(result.name)
    if not result.details:
        return [Annotation(level, result.summary or result.name, file=default_file, check=result.name)]
    out: List[Annotation] = []
    for detail in result.details:
        m_fl = _FILE_LINE_DETAIL_RE.match(detail)
        if m_fl:
            out.append(
                Annotation(
                    level,
                    m_fl.group(3),
                    file=m_fl.group(1),
                    line=int(m_fl.group(2)),
                    check=result.name,
                )
            )
            continue
        m_f = _FILE_ONLY_DETAIL_RE.match(detail)
        if m_f:
            out.append(Annotation(level, m_f.group(2), file=m_f.group(1), check=result.name))
            continue
        out.append(Annotation(level, detail, file=default_file, check=result.name))
    return out


_SUMMARY_ICONS = {
    "pass": "✅",
    "fail": "❌",
    "warn": "⚠️",
    "skip": "⏭️",
    "info": "ℹ️",
}


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_step_summary(results: Sequence[Result], mode: str = "fast") -> str:
    """Render a Markdown summary table suitable for `$GITHUB_STEP_SUMMARY`."""
    passed = sum(1 for r in results if r.status == "pass")
    failed = sum(1 for r in results if r.status == "fail")
    warned = sum(1 for r in results if r.status == "warn")
    skipped = sum(1 for r in results if r.status == "skip")

    lines = [
        f"## Palomar CI Check (`{mode}`)",
        "",
        "| Check | Status | Summary |",
        "| --- | --- | --- |",
    ]
    for r in results:
        icon = _SUMMARY_ICONS.get(r.status, "•")
        lines.append(f"| {_md_cell(r.name)} | {icon} {r.status} | {_md_cell(r.summary)} |")
    lines.append("")
    lines.append(
        f"**Totals:** {passed} passed, {failed} failed, {warned} warnings, {skipped} skipped"
    )

    detail_blocks: List[str] = []
    for r in results:
        if r.status in ("fail", "warn") and r.details:
            detail_blocks.append(f"### {r.name} ({r.status})")
            for item in r.details[:20]:
                detail_blocks.append(f"- `{item}`")
            if len(r.details) > 20:
                detail_blocks.append(f"- … and {len(r.details) - 20} more")
            detail_blocks.append("")
    if detail_blocks:
        lines.append("")
        lines.extend(detail_blocks)
    return "\n".join(lines).rstrip() + "\n"


def write_step_summary(
    results: Sequence[Result],
    mode: str = "fast",
    summary_path: Optional[str] = None,
) -> Optional[Path]:
    """Append the Markdown summary table to `$GITHUB_STEP_SUMMARY` (or `summary_path`)."""
    target = summary_path if summary_path is not None else os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return None
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(render_step_summary(results, mode=mode))
    return path


# -------------------------------------------------------------------- orchestrator

@dataclass
class CiCheckReport:
    """Complete output of `palomar-kit ci-check`."""

    root: Path
    mode: str
    results: List[Result] = field(default_factory=list)
    annotations: List[Annotation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(r.failed for r in self.results)

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok,
            "mode": self.mode,
            "results": [r.to_dict() for r in self.results],
            "annotations": [a.to_dict() for a in self.annotations],
        }


def run_ci_check(
    root: Path,
    *,
    mode: str = "fast",
    config: str = "comparator.json",
    metadata: str = "formalization.yaml",
    no_sandbox: bool = False,
    low_mem: Optional[bool] = None,
    allow_mathlib_build: bool = False,
    log: Log = _quiet,
) -> CiCheckReport:
    """Run static + CI-specific checks (`fast`), plus serial Lean checks when `mode == 'full'`."""
    if mode not in ("fast", "full"):
        raise ValueError(f"unsupported ci-check mode: {mode!r} (expected 'fast' or 'full')")

    resolved = root.resolve()
    results = checks.static_checks(resolved, config, metadata)
    annotations: List[Annotation] = []
    for res in results:
        annotations.extend(annotations_from_result(res))

    challenge_module = "Challenge"
    cfg: Optional[Dict[str, object]] = None
    cfg_error: Optional[str] = None
    try:
        cfg = checks.load_comparator(resolved, config)
        if isinstance(cfg, dict) and isinstance(cfg.get("challenge_module"), str):
            challenge_module = cfg["challenge_module"]
    except (OSError, ValueError) as exc:
        cfg_error = str(exc)

    hygiene_res, hygiene_ann = scan_lean_proof_hygiene(resolved, challenge_module)
    results.append(hygiene_res)
    annotations.extend(hygiene_ann)

    secrets_res, secrets_ann = scan_secrets_and_emails(resolved)
    results.append(secrets_res)
    annotations.extend(secrets_ann)

    if mode == "full":
        if cfg is None or not isinstance(cfg, dict):
            lean_err = Result(
                "Lean checks",
                "fail",
                f"cannot read {config}: {cfg_error or 'invalid comparator config'}",
            )
            results.append(lean_err)
            annotations.extend(annotations_from_result(lean_err))
        else:
            use_low_mem = low_memory_machine() if low_mem is None else low_mem
            theorems = cfg.get("theorem_names", [])
            build = leanrun.serial_build(
                resolved,
                low_mem=use_low_mem,
                wfail=True,
                allow_mathlib_build=allow_mathlib_build,
                log=log,
            )
            results.append(build)
            annotations.extend(annotations_from_result(build))
            if build.status == "pass":
                for res in (
                    leanrun.ppall_identity(
                        resolved,
                        str(cfg["challenge_module"]),
                        str(cfg["solution_module"]),
                        theorems,
                        use_low_mem,
                        log,
                    ),
                    leanrun.axiom_audit(
                        resolved,
                        str(cfg["solution_module"]),
                        theorems,
                        cfg.get("permitted_axioms", STANDARD_AXIOMS),
                        use_low_mem,
                        log,
                    ),
                    leanrun.comparator(resolved, config, no_sandbox=no_sandbox, log=log),
                ):
                    results.append(res)
                    annotations.extend(annotations_from_result(res))
            else:
                results.append(Result("Lean checks", "skip", "skipped because the build failed"))

    return CiCheckReport(root=resolved, mode=mode, results=results, annotations=annotations)
