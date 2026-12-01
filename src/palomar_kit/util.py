"""Small shared helpers: processes, tool discovery, versions, memory, private files."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

GIB = 1024 ** 3


# --------------------------------------------------------------------------- processes

def elan_bin_dirs() -> List[Path]:
    """Directories that may contain `lake`/`lean`, in priority order."""
    dirs = []
    if os.environ.get("ELAN_HOME"):
        dirs.append(Path(os.environ["ELAN_HOME"]) / "bin")
    dirs.append(Path.home() / ".elan" / "bin")
    return dirs


def tool_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The current environment with elan's bin directories appended to PATH."""
    env = dict(os.environ)
    path = env.get("PATH", "")
    for directory in elan_bin_dirs():
        if directory.is_dir() and str(directory) not in path.split(os.pathsep):
            path = path + os.pathsep + str(directory) if path else str(directory)
    env["PATH"] = path
    if extra:
        env.update(extra)
    return env


def find_tool(name: str) -> Optional[str]:
    """Locate an executable on PATH or in elan's bin directories."""
    return shutil.which(name, path=tool_env()["PATH"])


def run(cmd: Sequence[str], cwd: Optional[Path] = None, input: Optional[str] = None,
        env: Optional[Dict[str, str]] = None, timeout: Optional[float] = None,
        check: bool = False) -> subprocess.CompletedProcess:
    """Run a command, capturing text output. Never uses a shell."""
    return subprocess.run(list(cmd), cwd=str(cwd) if cwd else None, input=input,
                          env=env or tool_env(), capture_output=True, text=True,
                          timeout=timeout, check=check)


# --------------------------------------------------------------------------- versions

TOOLCHAIN_RE = re.compile(r"^(?:leanprover/lean4:)?v?(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?$")


def parse_toolchain(text: str) -> Optional[Tuple[int, int, int, int, int]]:
    """Sort key for `leanprover/lean4:v4.36.0` or `v4.35.0-rc2` (a release sorts after its rcs)."""
    m = TOOLCHAIN_RE.match(text.strip())
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    rc = m.group(4)
    return (major, minor, patch, 0 if rc is not None else 1, int(rc) if rc else 0)


def toolchain_tag(text: str) -> Optional[str]:
    """`leanprover/lean4:v4.36.0` → `v4.36.0`."""
    text = text.strip()
    if not parse_toolchain(text):
        return None
    tag = text.split(":", 1)[1] if ":" in text else text
    return tag if tag.startswith("v") else "v" + tag


def toolchain_at_least(text: str, minimum: str) -> bool:
    a, b = parse_toolchain(text), parse_toolchain(minimum)
    return a is not None and b is not None and a >= b


# --------------------------------------------------------------------------- machine

def total_memory_bytes() -> Optional[int]:
    system = platform.system()
    try:
        if system == "Darwin":
            out = run(["sysctl", "-n", "hw.memsize"], timeout=10).stdout.strip()
            return int(out)
        if system == "Linux":
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def swap_used_bytes() -> Optional[int]:
    system = platform.system()
    try:
        if system == "Darwin":
            out = run(["sysctl", "-n", "vm.swapusage"], timeout=10).stdout
            m = re.search(r"used = ([\d.]+)([KMG])", out)
            if m:
                scale = {"K": 1024, "M": 1024 ** 2, "G": GIB}[m.group(2)]
                return int(float(m.group(1)) * scale)
        if system == "Linux":
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0]) * 1024 if rest.split() else 0
            return info.get("SwapTotal", 0) - info.get("SwapFree", 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def low_memory_machine(threshold_gib: float = 16.0) -> bool:
    total = total_memory_bytes()
    return total is None or total <= threshold_gib * GIB


def human_bytes(n: Optional[int]) -> str:
    if n is None:
        return "unknown"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} TiB"


# --------------------------------------------------------------------------- files

def config_dir() -> Path:
    base = os.environ.get("PALOMAR_KIT_HOME")
    if base:
        return Path(base)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "palomar-kit"


def cache_dir() -> Path:
    base = os.environ.get("PALOMAR_KIT_CACHE")
    if base:
        return Path(base)
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "palomar-kit"


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private_json(path: Path, data: dict) -> None:
    """Write JSON readable only by the current user (directory 0700, file 0600)."""
    ensure_private_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def physical_lines(text: str) -> int:
    """LF/CRLF lines; an unterminated final line counts, a final LF adds none."""
    return text.count("\n") + int(bool(text) and not text.endswith("\n"))
