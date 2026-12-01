"""Checks that need Lean: serial builds, `pp.all` identity, axioms and `lake comparator`.

Everything here starts at most one `lean` process at a time, so an 8 GB machine
never runs Mathlib-sized elaborations in parallel.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import tomlmini
from .checks import lean_source_files
from .ui import Result
from .util import find_tool, low_memory_machine, run, tool_env

IMPORT_RE = re.compile(r"^\s*(?:public\s+|private\s+)?(?:meta\s+)?import\s+(?:all\s+)?(\S+)", re.M)
MARK = "PALOMARKIT"
LOW_MEM_ENV = {"LEAN_NUM_THREADS": "1"}

Log = Callable[[str], None]


def _quiet(_: str) -> None:
    pass


# --------------------------------------------------------------------------- modules

def module_name(root: Path, path: Path) -> str:
    return ".".join(path.relative_to(root).with_suffix("").parts)


def local_modules(root: Path) -> Dict[str, Path]:
    return {module_name(root, p): p for p in lean_source_files(root)
            if p.name != "lakefile.lean" and not p.is_symlink()}


def parse_imports(text: str) -> List[str]:
    return [m.group(1) for m in IMPORT_RE.finditer(text)]


def lib_roots(root: Path) -> List[Tuple[str, List[str], List[str]]]:
    """`(name, roots, globs)` for each `[[lean_lib]]` of a `lakefile.toml`."""
    lakefile = root / "lakefile.toml"
    if not lakefile.is_file():
        return []
    config = tomlmini.loads(lakefile.read_text(encoding="utf-8"))
    libs = []
    for lib in config.get("lean_lib", []):
        name = lib.get("name")
        roots = lib.get("roots") or [name]
        globs = lib.get("globs") or list(roots)
        libs.append((name, list(roots), list(globs)))
    return libs


def _in_glob(module: str, glob: str) -> bool:
    if glob.endswith(".+"):
        return module.startswith(glob[:-2] + ".")
    if glob.endswith(".*"):
        return module == glob[:-2] or module.startswith(glob[:-2] + ".")
    return module == glob


def build_order(root: Path, targets: Optional[Sequence[str]] = None) -> List[str]:
    """Local modules needed by the library targets, in dependency order."""
    modules = local_modules(root)
    graph = {name: [i for i in parse_imports(path.read_text(encoding="utf-8")) if i in modules]
             for name, path in modules.items()}
    if targets:
        wanted = set(targets)
    else:
        libs = lib_roots(root)
        wanted = {m for m in modules for _, roots, globs in libs
                  if m in roots or any(_in_glob(m, g) for g in globs)} if libs else set(modules)
    # close under local imports
    stack, needed = list(wanted), set()
    while stack:
        name = stack.pop()
        if name in needed or name not in graph:
            continue
        needed.add(name)
        stack.extend(graph[name])
    order: List[str] = []
    state: Dict[str, int] = {}

    def visit(name: str, trail: Tuple[str, ...]) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            raise ValueError("import cycle: " + " → ".join(trail + (name,)))
        state[name] = 1
        for dep in sorted(graph[name]):
            if dep in needed:
                visit(dep, trail + (name,))
        state[name] = 2
        order.append(name)

    for name in sorted(needed):
        visit(name, ())
    return order


# --------------------------------------------------------------------------- guards

def running_lean_processes() -> List[str]:
    """Other `lean` processes (they would compete for memory)."""
    try:
        out = run(["ps", "-A", "-o", "pid=,comm="], timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    hits = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and os.path.basename(parts[1]) == "lean" and int(parts[0]) != os.getpid():
            hits.append(line.strip())
    return hits


def mathlib_built(root: Path) -> bool:
    packages = root / ".lake" / "packages"
    if not (packages / "mathlib").is_dir():
        return True  # project without Mathlib
    return (packages / "mathlib/.lake/build/lib/lean/Mathlib.olean").is_file()


def lake_env(low_mem: bool) -> Dict[str, str]:
    return tool_env(LOW_MEM_ENV if low_mem else None)


# --------------------------------------------------------------------------- build

def serial_build(root: Path, low_mem: Optional[bool] = None, wfail: bool = True,
                 allow_mathlib_build: bool = False, log: Log = _quiet) -> Result:
    """Build every local module one at a time, then replay the whole build with --wfail."""
    lake = find_tool("lake")
    if not lake:
        return Result("serial build", "fail", "`lake` not found (install elan or set ELAN_HOME)")
    if low_mem is None:
        low_mem = low_memory_machine()
    if not mathlib_built(root) and not allow_mathlib_build:
        return Result("serial build", "fail",
                      "Mathlib is not built: run `lake exe cache get` (or init --mathlib-from) first; "
                      "building Mathlib here would start many lean processes")
    others = running_lean_processes()
    if others and low_mem:
        return Result("serial build", "fail", f"{len(others)} other lean process(es) running",
                      others[:5] + ["wait for them to finish, or pass --force-parallel"])
    try:
        order = build_order(root)
    except ValueError as exc:
        return Result("serial build", "fail", str(exc))
    env = lake_env(low_mem)
    details, start = [], time.monotonic()
    for module in order:
        t0 = time.monotonic()
        log(f"lake build {module}")
        proc = subprocess.run([lake, "build", module], cwd=str(root), env=env,
                              capture_output=True, text=True)
        took = time.monotonic() - t0
        if proc.returncode != 0:
            tail = (proc.stdout + proc.stderr).strip().splitlines()[-25:]
            return Result("serial build", "fail", f"{module} failed after {took:.0f}s", tail)
        details.append(f"{module} ({took:.0f}s)")
    if wfail:
        log("lake --wfail build (replay)")
        proc = subprocess.run([lake, "--wfail", "build"], cwd=str(root), env=env,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            tail = (proc.stdout + proc.stderr).strip().splitlines()[-25:]
            return Result("serial build", "fail", "`lake --wfail build` failed (warnings count as errors)", tail)
    mode = "low-memory serial" if low_mem else "serial"
    return Result("serial build", "pass",
                  f"{len(order)} modules, {mode}, {time.monotonic() - start:.0f}s"
                  + (", --wfail clean" if wfail else ""), details)


# --------------------------------------------------------------------------- Lean scripts

def run_lean_snippet(root: Path, source: str, low_mem: bool = True,
                     timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    """Write `source` to a temporary file and run `lake env lean` on it from `root`."""
    lake = find_tool("lake")
    if not lake:
        raise FileNotFoundError("lake not found")
    with tempfile.TemporaryDirectory(prefix="palomar-kit-") as tmp:
        path = Path(tmp) / "PalomarKitCheck.lean"
        path.write_text(source, encoding="utf-8")
        return subprocess.run([lake, "env", "lean", "-DElab.async=false", str(path)],
                              cwd=str(root), env=lake_env(low_mem), capture_output=True,
                              text=True, timeout=timeout)


LIST_DECLS = """\
import @@MODULE@@
open Lean Elab Command in
#eval show CommandElabM Unit from do
  let env ← getEnv
  match env.getModuleIdx? `@@MODULE@@ with
  | none => IO.println "PALOMARKIT\\terror\\tmodule-not-loaded"
  | some idx =>
    for n in (env.header.moduleData[idx]!).constNames do
      if let some ci := env.find? n then
        let k := match ci with
          | .defnInfo _ => "def" | .thmInfo _ => "theorem" | .inductInfo _ => "inductive"
          | .opaqueInfo _ => "opaque" | .axiomInfo _ => "axiom" | .ctorInfo _ => "ctor"
          | .recInfo _ => "rec" | .quotInfo _ => "quot"
        IO.println s!"PALOMARKIT\\t{k}\\t{n}"
"""

AUX_SUFFIX = re.compile(
    r"\.(?:_.*|match_\d+|proof_\d+|eq_\d+|eq_def|eq_unfold|rec|recOn|casesOn|noConfusion"
    r"|noConfusionType|below|brecOn|binductionOn|ibelow|sizeOf_spec|injEq|inj|ctorIdx"
    r"|_sunfold|_unfold|_unsafe_rec)$")


def parse_decl_list(output: str) -> List[Tuple[str, str]]:
    decls = []
    for line in output.splitlines():
        if line.startswith(MARK + "\t"):
            _, kind, name = line.split("\t", 2)
            decls.append((kind, name.strip()))
    return decls


def comparable_decls(decls: Iterable[Tuple[str, str]], theorems: Sequence[str]) -> List[Tuple[str, str]]:
    """Declarations whose statement must agree between Challenge and Solution."""
    keep = []
    for kind, name in decls:
        if kind in ("ctor", "rec", "quot") or AUX_SUFFIX.search(name):
            continue
        if kind == "theorem" and name not in theorems:
            continue
        keep.append((kind, name))
    return keep


def _print_script(module: str, decls: Sequence[Tuple[str, str]]) -> str:
    lines = [f"import {module}", "set_option pp.all true", "set_option pp.proofs true"]
    for kind, name in decls:
        lines.append(f'#eval IO.println "{MARK}-BEGIN {name}"')
        lines.append(f"#check @{name}" if kind == "theorem" else f"#print {name}")
    lines.append(f'#eval IO.println "{MARK}-END"')
    return "\n".join(lines) + "\n"


def split_prints(output: str) -> Dict[str, str]:
    blocks: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in output.splitlines():
        if line.startswith(MARK + "-BEGIN "):
            current = line[len(MARK) + 7:].strip()
            blocks[current] = []
        elif line.startswith(MARK + "-END"):
            current = None
        elif current is not None:
            blocks[current].append(line)
    return {k: "\n".join(v).strip() for k, v in blocks.items()}


def ppall_identity(root: Path, challenge: str, solution: str, theorems: Sequence[str],
                   low_mem: bool = True, log: Log = _quiet) -> Result:
    """Compare fully elaborated (`pp.all`) definitions and theorem types of both modules."""
    log(f"listing declarations of {challenge}")
    listed = run_lean_snippet(root, LIST_DECLS.replace("@@MODULE@@", challenge), low_mem)
    decls = parse_decl_list(listed.stdout)
    if listed.returncode != 0 or not decls or decls[0][0] == "error":
        return Result("pp.all identity", "fail", f"could not list the declarations of {challenge}",
                      (listed.stdout + listed.stderr).strip().splitlines()[-15:])
    axioms = [n for k, n in decls if k == "axiom"]
    compare = comparable_decls(decls, theorems)
    missing = [t for t in theorems if t not in {n for _, n in compare}]
    if missing:
        return Result("pp.all identity", "fail", "compared theorems missing from the Challenge", missing)
    sides = {}
    for module in (challenge, solution):
        log(f"printing {len(compare)} declarations from {module} with pp.all")
        proc = run_lean_snippet(root, _print_script(module, compare), low_mem)
        if proc.returncode != 0:
            return Result("pp.all identity", "fail", f"printing from {module} failed",
                          (proc.stdout + proc.stderr).strip().splitlines()[-15:])
        sides[module] = split_prints(proc.stdout)
    differing = [n for _, n in compare if sides[challenge].get(n) != sides[solution].get(n)]
    details = [f"{kind} {name}" for kind, name in compare]
    if axioms:
        return Result("pp.all identity", "fail", "the Challenge declares axioms", axioms)
    if differing:
        return Result("pp.all identity", "fail",
                      f"{len(differing)} declaration(s) elaborate differently", differing)
    defs = sum(k != "theorem" for k, _ in compare)
    return Result("pp.all identity", "pass",
                  f"{defs} definition(s) and {len(compare) - defs} theorem type(s) identical", details)


AXIOM_LINE = re.compile(r"'([^']+)' depends on axioms: \[([^\]]*)\]")
NO_AXIOM_LINE = re.compile(r"'([^']+)' does not depend on any axioms")


def parse_axioms(output: str) -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = {}
    for m in AXIOM_LINE.finditer(output):
        found[m.group(1)] = [a.strip() for a in m.group(2).split(",") if a.strip()]
    for m in NO_AXIOM_LINE.finditer(output):
        found[m.group(1)] = []
    return found


def axiom_audit(root: Path, solution: str, theorems: Sequence[str], permitted: Sequence[str],
                low_mem: bool = True, log: Log = _quiet) -> Result:
    log(f"#print axioms for {len(theorems)} theorem(s)")
    source = f"import {solution}\n" + "".join(f"#print axioms {t}\n" for t in theorems)
    proc = run_lean_snippet(root, source, low_mem)
    found = parse_axioms(proc.stdout)
    details, bad = [], []
    for theorem in theorems:
        used = found.get(theorem)
        if used is None:
            bad.append(f"{theorem}: no axiom report (does it exist in {solution}?)")
            continue
        extra = [a for a in used if a not in permitted]
        details.append(f"{theorem}: [{', '.join(used)}]")
        if extra:
            bad.append(f"{theorem}: forbidden axiom(s) {', '.join(extra)}")
    if proc.returncode != 0 or bad:
        return Result("axiom audit", "fail", f"{len(bad)} problem(s)",
                      bad + (proc.stdout + proc.stderr).strip().splitlines()[-5:])
    return Result("axiom audit", "pass", "only " + ", ".join(sorted(set(permitted))), details)


# --------------------------------------------------------------------------- comparator

def toolchain_prefix(root: Path) -> Optional[Path]:
    lean = find_tool("lean")
    if not lean:
        return None
    proc = run([lean, "--print-prefix"], cwd=root)
    return Path(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None


def comparator(root: Path, config: str = "comparator.json", no_sandbox: bool = False,
               kernels: bool = True, log: Log = _quiet) -> Result:
    lake = find_tool("lake")
    if not lake:
        return Result("lake comparator", "fail", "`lake` not found")
    sandbox = shutil.which("bwrap") is not None
    if not sandbox and not no_sandbox:
        return Result("lake comparator", "skip",
                      "bubblewrap (`bwrap`) is not installed; on Linux install it, or for your own "
                      "trusted project pass --no-sandbox (the result is then not sandboxed)")
    cfg = json.loads((root / config).read_text(encoding="utf-8"))
    cfg.pop("enable_nanoda", None)
    prefix = toolchain_prefix(root)
    used = ["Lean"]
    if kernels and prefix is not None:
        external = {name: [str(prefix / "bin" / binary)]
                    for name, binary in (("nanoda", "nanoda_bin"), ("con-ron", "con-ron"))
                    if (prefix / "bin" / binary).is_file()}
        if external:
            cfg["external_kernels"] = external
            used = list(external) + used
    with tempfile.TemporaryDirectory(prefix="palomar-kit-") as tmp:
        path = Path(tmp) / "comparator.json"
        path.write_text(json.dumps(cfg, indent=2) + "\n")
        cmd = [lake, "comparator", "--config", str(path)]
        if not sandbox:
            cmd.append("--inadvisably-no-sandbox")
        log(" ".join(cmd[1:]))
        proc = subprocess.run(cmd, cwd=str(root), env=tool_env(), capture_output=True, text=True)
    output = proc.stdout + proc.stderr
    accepted = [line.strip() for line in output.splitlines() if "accepts the solution" in line]
    if proc.returncode == 0 and "Your solution is okay!" in output:
        note = "" if sandbox else " (no sandbox: trusted local project only)"
        return Result("lake comparator", "pass",
                      f"accepted by {', '.join(used)} kernel(s){note}", accepted)
    tail = [line for line in output.splitlines() if not line.startswith("Exporting")][-20:]
    return Result("lake comparator", "fail", "Comparator rejected the solution", tail)


# --------------------------------------------------------------------------- transfer

def run_transfer(fc_root: Path, file: Path, low_mem: bool = True) -> Result:
    lake = find_tool("lake")
    if not lake:
        return Result("type_of% transfer", "fail", "`lake` not found")
    proc = subprocess.run([lake, "env", "lean", "-DElab.async=false", str(file.resolve())],
                          cwd=str(fc_root), env=lake_env(low_mem), capture_output=True, text=True)
    output = proc.stdout + proc.stderr
    found = parse_axioms(output)
    errors = [line for line in output.splitlines() if ": error" in line][:10]
    if proc.returncode != 0 or errors:
        return Result("type_of% transfer", "fail", "the transfer file does not compile", errors or
                      output.strip().splitlines()[-15:])
    details = [f"{name}: [{', '.join(axioms)}]" for name, axioms in found.items()]
    bad = [d for name, axioms in found.items() for d in axioms
           if d not in ("propext", "Classical.choice", "Quot.sound")]
    if bad:
        return Result("type_of% transfer", "fail", "non-standard axioms", details)
    return Result("type_of% transfer", "pass", f"{len(found)} upstream declaration(s) proved", details)
