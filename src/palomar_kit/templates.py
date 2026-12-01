"""File templates for `palomar-kit init`.

The layout follows PalomarRegistry/PalomarTemplate (Apache-2.0): a small audited
`Challenge.lean`, a `Solution.lean` proving the same declarations from a library,
`comparator.json`, `formalization.yaml` (v0.4) and CI. Tokens look like `@@NAME@@`.
"""

from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"


def data_text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def render(template: str, **values: str) -> str:
    text = template
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", value)
    if "@@" in text:
        leftover = text[text.index("@@"):text.index("@@") + 40]
        raise ValueError(f"unrendered template token near: {leftover!r}")
    return text


LAKEFILE = """\
name = "@@PACKAGE@@"
version = "0.1.0"
defaultTargets = ["@@LIB@@", "Challenge", "Solution"]

[leanOptions]
autoImplicit = false
relaxedAutoImplicit = false

[[require]]
name = "mathlib"
git = "@@MATHLIB_GIT@@"
rev = "@@MATHLIB_REV@@"

[[lean_lib]]
name = "@@LIB@@"

[[lean_lib]]
name = "Challenge"
roots = ["Challenge"]
# The `sorry`s in Challenge.lean are the deliberate statement holes that Comparator
# fills from Solution.lean; do not report them as warnings.
[lean_lib.leanOptions]
warn.sorry = false

[[lean_lib]]
name = "Solution"
roots = ["Solution"]
"""

CHALLENGE = """\
module

public import Mathlib.Data.Nat.Basic

@[expose] public section

/-!
# @@TITLE@@ (statement)

This is the small, trusted surface a mathematical reader audits. Use ordinary Mathlib
definitions where possible, document every new definition precisely, and state every
headline claim here without hiding hypotheses. Leave each proof as `sorry`: Comparator
checks that `Solution.lean` proves exactly these declarations.
-/

namespace @@NAMESPACE@@

/-- Replace this toy statement and docstring with the result being submitted. -/
theorem main_result (n : ℕ) : n + n = 2 * n := by
  sorry

end @@NAMESPACE@@
"""

SOLUTION = """\
module

public import @@LIB@@

@[expose] public section

/-!
# @@TITLE@@ (solution)

Restate every definition of `Challenge.lean` verbatim, then prove each advertised theorem
from the library. Keep library declarations in a different namespace (here
`@@NAMESPACE@@.Internal`) so that they never clash with the restated ones.
-/

namespace @@NAMESPACE@@

theorem main_result (n : ℕ) : n + n = 2 * n :=
  Internal.add_self_eq_two_mul n

end @@NAMESPACE@@
"""

ROOT = """\
module

public import @@LIB@@.Basic
"""

BASIC = """\
module

public import Mathlib.Data.Nat.Basic

@[expose] public section

/-!
# Proof development

Replace this example with the library containing the proof.
-/

namespace @@NAMESPACE@@.Internal

/-- The library result used by `Solution.lean`. -/
theorem add_self_eq_two_mul (n : ℕ) : n + n = 2 * n :=
  (Nat.two_mul n).symm

end @@NAMESPACE@@.Internal
"""

GITIGNORE = """\
/.cache/
/.lake/
/docbuild/.lake/
AxiomAudit.lean
"""

README = """\
# @@TITLE@@

A Lean 4 formalization prepared for the [Palomar Registry](https://palomar-registry.org/).

- `Challenge.lean`: the statement of record (audit this file).
- `Solution.lean`: the same declarations, proved from the library `@@LIB@@`.
- `comparator.json`: the declarations and axioms that Comparator checks.
- `formalization.yaml`: Palomar metadata (sources, scope, automation, review).

## Check locally

```bash
palomar-kit check --full
```

## Submit

Push, wait for the `CI` and `Palomar preflight` workflows to pass, then submit at
<https://submit.palomar-registry.org/>.
"""

CI = """\
name: CI

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  build:
    name: Build with Lean (warnings are errors) and audit axioms
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - name: Check Lean source requirements before builds
        run: python3 scripts/check-lean-sources.py
      - uses: leanprover/lean-action@38fbc41a8c28c4cbaec22d7f7de508ec2e7c0dd9
        with:
          build: true
          build-args: "--wfail"
      - name: Axiom audit
        run: |
          python3 - <<'PY'
          import json, re, subprocess, sys
          cfg = json.load(open("comparator.json"))
          lines = [f"import {cfg['solution_module']}"]
          lines += [f"#print axioms {name}" for name in cfg["theorem_names"]]
          open("AxiomAudit.lean", "w").write("\\n".join(lines) + "\\n")
          out = subprocess.run(["lake", "env", "lean", "AxiomAudit.lean"],
                               capture_output=True, text=True)
          print(out.stdout + out.stderr)
          allowed = set(cfg["permitted_axioms"])
          found = re.findall(r"depends on axioms: \\[([^\\]]*)\\]", out.stdout)
          used = {a.strip() for group in found for a in group.split(",") if a.strip()}
          ok = out.returncode == 0 and used <= allowed and "sorryAx" not in out.stdout
          sys.exit(0 if ok else 1)
          PY

  comparator:
    name: Check statement against solution (lake comparator)
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - uses: leanprover/lean-action@38fbc41a8c28c4cbaec22d7f7de508ec2e7c0dd9
        with:
          build: false
      - name: Install bubblewrap for lake comparator's sandbox
        run: |
          sudo apt-get update -qq >/dev/null
          sudo apt-get install -y -qq bubblewrap >/dev/null
          sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
      - name: Run the toolchain's lake comparator (Lean, NanoDa and con-ron kernels)
        run: ./scripts/verify-comparator.sh
"""

PREFLIGHT = """\
name: Palomar preflight

# Palomar's own mechanical preflight, required before submitting:
# https://submit.palomar-registry.org/llms.txt
on:
  workflow_dispatch:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  palomar-preflight:
    uses: PalomarRegistry/PalomarSubmission/.github/workflows/submission.yml@@@PIPELINE@@
    with:
      repository: ${{ github.repository }}
      commit: ${{ github.sha }}
      pipeline_commit: @@PIPELINE@@
      request_id: @@REQUEST_ID@@
      mode: full
      execution_profile: palomar-standard-v1
      options: '{"comparator_config_path":"comparator.json","authorization_relationship":"@@RELATIONSHIP@@"}'
"""
