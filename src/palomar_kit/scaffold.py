"""`palomar-kit init` and `palomar-kit cache`: scaffolding and zero-copy cache reuse."""

from __future__ import annotations

import json
import os
import platform
import random
import re
import shutil
import string
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import PALOMAR_MIN_TOOLCHAIN, PALOMAR_PIPELINE_COMMIT, templates
from .util import parse_toolchain, run, toolchain_at_least, toolchain_tag

DEFAULT_TOOLCHAIN = "leanprover/lean4:v4.36.0"
DEFAULT_MATHLIB_GIT = "https://github.com/leanprover-community/mathlib4"
LIB_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
NAMESPACE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*(\.[A-Za-z_][A-Za-z0-9_']*)*$")
RELATIONSHIPS = {
    "maintainer": "I am a responsible author or maintainer",
    "approved": "I have approval from a responsible author or maintainer",
}


class ScaffoldError(RuntimeError):
    pass


# --------------------------------------------------------------------------- caches

@dataclass
class MathlibCache:
    """A built Mathlib checkout inside some Lake project's `.lake/packages`."""

    project: Path
    toolchain: Optional[str]
    rev: Optional[str]
    tags: List[str] = field(default_factory=list)
    built: bool = False

    @property
    def packages(self) -> Path:
        return self.project / ".lake" / "packages"

    def describe(self) -> str:
        tag = ",".join(self.tags) or "untagged"
        state = "built" if self.built else "NOT built"
        rev = (self.rev or "?")[:12]
        return f"{self.project}  [{self.toolchain or '?'} | mathlib {tag} @ {rev} | {state}]"


def inspect_cache(project: Path) -> Optional[MathlibCache]:
    mathlib = project / ".lake" / "packages" / "mathlib"
    if not (mathlib / "lean-toolchain").is_file():
        return None
    toolchain = (mathlib / "lean-toolchain").read_text().strip()
    rev = tags = None
    try:
        rev = run(["git", "-C", str(mathlib), "rev-parse", "HEAD"], timeout=30).stdout.strip() or None
        out = run(["git", "-C", str(mathlib), "tag", "--points-at", "HEAD"], timeout=30).stdout
        tags = [t for t in out.split() if t]
    except (OSError, subprocess.SubprocessError):
        pass
    built = (mathlib / ".lake" / "build" / "lib" / "lean" / "Mathlib.olean").is_file()
    return MathlibCache(project=project, toolchain=toolchain, rev=rev, tags=tags or [], built=built)


SKIP_DIRS = {".git", "node_modules", "Library", ".Trash", ".cache", "__pycache__", ".venv",
             "venv", "Applications", "Pictures", "Movies", "Music"}


def find_caches(roots: List[Path], max_depth: int = 4) -> List[MathlibCache]:
    """Find Lake projects with a Mathlib checkout under `roots` (not following symlinks)."""
    found: Dict[Path, MathlibCache] = {}
    for root in roots:
        root = root.expanduser().resolve()
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for directory, subdirs, _files in os.walk(root, followlinks=False):
            path = Path(directory)
            if (path / ".lake" / "packages" / "mathlib").is_dir():
                cache = inspect_cache(path)
                if cache:
                    found[path] = cache
            if len(path.parts) - base_depth >= max_depth:
                subdirs[:] = []
                continue
            subdirs[:] = sorted(d for d in subdirs
                                if d not in SKIP_DIRS and not d.startswith(".")
                                and not (path / d).is_symlink())
    return sorted(found.values(), key=lambda c: str(c.project))


def clone_tree(src: Path, dst: Path) -> str:
    """Copy a directory tree as cheaply as the filesystem allows.

    macOS/APFS: `cp -c -R` (clonefile: instant, no extra space until files change).
    Linux: `cp -R --reflink=auto` (copy-on-write on btrfs/XFS, plain copy elsewhere).
    Returns the method used.
    """
    if dst.exists():
        raise ScaffoldError(f"{dst} already exists")
    dst.parent.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    attempts = []
    if system == "Darwin":
        attempts.append((["cp", "-c", "-R", str(src), str(dst)], "apfs-clone"))
    elif system == "Linux":
        attempts.append((["cp", "-R", "--reflink=auto", str(src), str(dst)], "reflink-or-copy"))
    for cmd, method in attempts:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
        except OSError:
            continue
        if result.returncode == 0:
            return method
        if dst.exists():
            shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True)
    return "copy"


def manifest_from_source(source_project: Path, package: str, mathlib_tag: str) -> dict:
    manifest_path = source_project / "lake-manifest.json"
    if not manifest_path.is_file():
        raise ScaffoldError(f"{manifest_path} not found: the cache source must be a Lake project")
    source = json.loads(manifest_path.read_text())
    packages = []
    mathlib_seen = False
    for entry in source.get("packages", []):
        entry = dict(entry)
        if entry.get("name") == "mathlib":
            entry["inputRev"] = mathlib_tag
            entry["inherited"] = False
            mathlib_seen = True
        packages.append(entry)
    if not mathlib_seen:
        raise ScaffoldError(f"{manifest_path} has no mathlib package")
    return {"version": source.get("version", "1.1.0"), "packagesDir": ".lake/packages",
            "packages": packages, "name": package, "lakeDir": ".lake",
            "fixedToolchain": source.get("fixedToolchain", False)}


# --------------------------------------------------------------------------- init

@dataclass
class InitReport:
    root: Path
    files: List[str]
    toolchain: str
    cache_method: Optional[str] = None
    cache_seconds: Optional[float] = None
    cache_source: Optional[Path] = None
    notes: List[str] = field(default_factory=list)


def random_request_id(seed: Optional[str] = None) -> str:
    """A 12-character lowercase alphanumeric request id for the preflight workflow."""
    rng = random.Random(seed)
    return "".join(rng.choice(string.ascii_lowercase + string.digits) for _ in range(12))


def init_project(dest: Path, name: str, namespace: Optional[str] = None,
                 title: Optional[str] = None, toolchain: Optional[str] = None,
                 mathlib_from: Optional[Path] = None, mathlib_git: Optional[str] = None,
                 relationship: str = "maintainer", pipeline_commit: str = PALOMAR_PIPELINE_COMMIT,
                 git_author: Optional[str] = None, git_init: bool = True,
                 force: bool = False) -> InitReport:
    """Create a Palomar-ready Lean project at `dest`."""
    if not LIB_NAME_RE.match(name):
        raise ScaffoldError(f"library name {name!r} must look like `MyProof` (letters, digits, _)")
    namespace = namespace or name
    if not NAMESPACE_RE.match(namespace):
        raise ScaffoldError(f"namespace {namespace!r} is not a plain Lean name")
    if relationship not in RELATIONSHIPS:
        raise ScaffoldError(f"relationship must be one of {sorted(RELATIONSHIPS)}")
    if not re.fullmatch(r"[0-9a-f]{40}", pipeline_commit):
        raise ScaffoldError("pipeline commit must be a full 40-character lowercase SHA")
    dest = dest.expanduser().resolve()
    if dest.exists() and any(dest.iterdir()) and not force:
        raise ScaffoldError(f"{dest} exists and is not empty (use --force to write into it)")
    title = title or name

    cache: Optional[MathlibCache] = None
    if mathlib_from is not None:
        cache = inspect_cache(mathlib_from.expanduser().resolve())
        if cache is None:
            raise ScaffoldError(f"{mathlib_from} has no .lake/packages/mathlib checkout")
        if not cache.built:
            raise ScaffoldError(f"Mathlib in {cache.project} is not built; run `lake exe cache get` there first")
        if toolchain and parse_toolchain(toolchain) != parse_toolchain(cache.toolchain or ""):
            raise ScaffoldError(f"--toolchain {toolchain} does not match the cache's {cache.toolchain}")
        toolchain = cache.toolchain
    toolchain = toolchain or DEFAULT_TOOLCHAIN
    if parse_toolchain(toolchain) is None:
        raise ScaffoldError(f"cannot parse toolchain {toolchain!r}")
    if not toolchain.startswith("leanprover/lean4:"):
        toolchain = "leanprover/lean4:" + (toolchain if toolchain.startswith("v") else "v" + toolchain)
    tag = toolchain_tag(toolchain)
    report = InitReport(root=dest, files=[], toolchain=toolchain)
    if not toolchain_at_least(toolchain, PALOMAR_MIN_TOOLCHAIN):
        report.notes.append(f"{toolchain} is older than Palomar's minimum {PALOMAR_MIN_TOOLCHAIN}; "
                            "the project builds but cannot be registered")

    mathlib_git = mathlib_git or DEFAULT_MATHLIB_GIT
    if cache is not None:
        manifest = manifest_from_source(cache.project, name, tag)
        for entry in manifest["packages"]:
            if entry.get("name") == "mathlib" and entry.get("url"):
                mathlib_git = entry["url"]  # keep the URL Lake already knows, so it never re-clones
            if entry.get("name") == "mathlib" and cache.rev and entry.get("rev") != cache.rev:
                raise ScaffoldError(f"{cache.project}/lake-manifest.json pins mathlib "
                                    f"{entry.get('rev')} but the checkout is at {cache.rev}")

    values = dict(PACKAGE=name, LIB=name, NAMESPACE=namespace, TITLE=title,
                  MATHLIB_GIT=mathlib_git, MATHLIB_REV=tag, PIPELINE=pipeline_commit,
                  REQUEST_ID=random_request_id(name), RELATIONSHIP=RELATIONSHIPS[relationship])
    files = {
        "lean-toolchain": toolchain + "\n",
        "lakefile.toml": templates.render(templates.LAKEFILE, **values),
        "Challenge.lean": templates.render(templates.CHALLENGE, **values),
        "Solution.lean": templates.render(templates.SOLUTION, **values),
        f"{name}.lean": templates.render(templates.ROOT, **values),
        f"{name}/Basic.lean": templates.render(templates.BASIC, **values),
        "comparator.json": json.dumps({
            "challenge_module": "Challenge",
            "solution_module": "Solution",
            "theorem_names": [f"{namespace}.main_result"],
            "definition_names": [],
            "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
        }, indent=2) + "\n",
        "formalization.yaml": templates.data_text("formalization-template.yaml"),
        "LICENSE": templates.data_text("LICENSE-Apache-2.0.txt"),
        ".gitignore": templates.GITIGNORE,
        "README.md": templates.render(templates.README, **values),
        ".github/workflows/ci.yml": templates.CI,
        ".github/workflows/palomar-preflight.yml": templates.render(templates.PREFLIGHT, **values),
        "scripts/verify-comparator.sh": templates.data_text("verify-comparator.sh"),
        "scripts/check-lean-sources.py": templates.data_text("check-lean-sources.py"),
    }
    dest.mkdir(parents=True, exist_ok=True)
    for relative, text in files.items():
        path = dest / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        report.files.append(relative)
    os.chmod(dest / "scripts" / "verify-comparator.sh", 0o755)

    if cache is not None:
        (dest / "lake-manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
        report.files.append("lake-manifest.json")
        start = time.monotonic()
        report.cache_method = clone_tree(cache.packages, dest / ".lake" / "packages")
        report.cache_seconds = time.monotonic() - start
        report.cache_source = cache.project
    else:
        report.notes.append("no Mathlib cache was reused: run `lake update` (it downloads Mathlib) "
                            "or re-run init with --mathlib-from <a built project>")

    if git_init and not (dest / ".git").exists():
        if run(["git", "init", "-q", "-b", "main"], cwd=dest).returncode == 0 and git_author:
            m = re.fullmatch(r"\s*(.+?)\s*<([^>]+)>\s*", git_author)
            if not m:
                raise ScaffoldError("--git-author must look like 'Name <email>'")
            run(["git", "config", "user.name", m.group(1)], cwd=dest)
            run(["git", "config", "user.email", m.group(2)], cwd=dest)
    return report
