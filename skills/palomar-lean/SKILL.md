---
name: palomar-lean
description: Prepare, check and submit a Lean 4 formalization to the Palomar Registry and link it from google-deepmind/formal-conjectures, on a small-memory machine. Use when the user wants to formalize a `research solved` statement from formal-conjectures, check whether someone already did it, scaffold a Palomar Challenge/Solution repository, run Palomar's checks locally (module headers, line limits, pp.all identity, axioms, lake comparator), plan a proof by kernel computation without native_decide (benchmark the three kernels first), write a type_of% transfer check, submit with the no-browser gh protocol, or open the `@[formal_proof]` PR.
---

# Palomar + formal-conjectures workflow (palomar-lean-kit)

This skill drives the `palomar-kit` CLI (https://github.com/liuhua3251/palomar-lean-kit).
Run it as `palomar-kit …` if installed, or `<kit>/bin/palomar-kit …` from a checkout.
If `lake` is not on PATH, set `ELAN_HOME` (or source the user's environment script) first.

## Ground rules (do not break these)

1. **One Lean process at a time.** Never start two `lake build` / `lean` runs together, and
   never let Lake build Mathlib itself on an 8 GB machine. `palomar-kit check` builds one
   module per call with `LEAN_NUM_THREADS=1` and refuses to start if another `lean` runs.
2. **Upstream actions need the user's explicit yes**: creating repositories, pushing,
   opening issues/PRs, submitting to Palomar, registering. Say what you will do and wait.
3. **Never drive the Palomar browser sign-in.** The `gh` path (`palomar-kit submit`) is
   allowed, but first show the user the repository, commit, comparator path and the
   relationship you will declare (a permanent claim about *them*) and get agreement.
   Only then pass `--yes`.
4. **Never register on your own initiative.** Show the user the review (`palomar-kit review`),
   explain that registration publishes the repository, commit and review permanently, and
   run `palomar-kit register --review-sha256 … --confirm` only when they tell you to.
   Do not paste a review anywhere public before registration.
5. **The access token is a credential.** It lives in `~/.config/palomar-kit/submissions/`
   (mode 0600). Never print, log or commit it.
6. **Honest metadata.** Disclose AI assistance in `formalization.yaml` (`automation`),
   and record earlier formalizations (including aggregator proofs) in
   `related_formalizations`. Palomar rejects deceptive or promotional metadata.

## 1. Environment

```bash
palomar-kit doctor        # RAM/swap, lake/lean, bubblewrap, gh scopes (submit needs `gist`)
palomar-kit cache list --root ~/   # built Mathlib checkouts you can reuse
```

Palomar needs Lean ≥ v4.35.0-rc2, and the project toolchain must equal the Mathlib
revision's `lean-toolchain` exactly. Pick a cache whose toolchain you want to target.

## 2. Prior-work check ("three checks") before writing any Lean

```bash
palomar-kit collide erdos_611 bollobas_erdos "Erdős Problem 611"
```

It runs:

1. **Palomar Registry** (`data.palomar-registry.org/api/v1/results?q=…`). A hit is
   flagged only if a term occurs in the title or theorem names; read flagged entries.
2. **formal-conjectures PRs and issues** (`gh search prs/issues`; `erdos_NNN` is expanded to
   `ErdosProblems/NNN` and `Erdős Problem NNN`). Flagged titles mention proofs, links or
   Palomar. Open them: a "formalise problem N" PR only adds the statement, while
   "link formal proof" or "prove …" PRs are collisions. For a claimed issue, check whether
   the author ticked "I plan to add this myself".
3. **Aggregators** (file trees of `lefttosolve2/open-math-agents` and `plby/lean-proofs`,
   cached for a day) plus GitHub code search outside formal-conjectures. Open a flagged
   file and check that it is a complete proof: grep for `sorry`, but note that some
   aggregator files mention `sorry` only in a header comment.

Also search the mathematics (theorem names, author names, e.g. "Sidorenko trees"), not just
problem numbers: several Palomar authors register whole textbook areas.
Interpretation:
- Registered on Palomar, or an open/merged `formal_proof` PR → choose another target.
- Only an unregistered aggregator proof → tell the user. It is their decision whether that
  counts as a collision; if they proceed, record it as `relationship: independent`.
- An open PR that proves some of the same cases in formal-conjectures, or states them with an
  informal proof, is not a `formal_proof` link but still overlaps: tell the user, record it as
  `independent`, and name it in your own PR description with an offer to rebase.
- open-math-agents also keeps reduction trees (`reductions/<Decl>.R1….lean` with `def H1`,
  `def H2`, and `proofs/<Decl>.R1….H1.lean`). A proved leaf covers its `H`, so read the
  definitions along the tree, and date the files with
  `gh api 'repos/lefttosolve2/open-math-agents/commits?path=<file>'`.
- A public proof for a sequence *defined by a recurrence or a generating function* overlaps with a
  proof for the objects that the sequence counts, although the statements differ (OEIS A080795:
  two such proofs). Tell the user, say in the metadata what each one defines and proves, with
  commit and date, and whether you read it. Search code for the OEIS numbers and for the
  mathematical name; aggregators are not the only place.
- Record what is still listed as open, with the date on which you looked ("as of December 2026,
  listed as conjectured in OEIS A080795"), and do not turn that into a priority claim.
- Choose a library namespace that no earlier public development of the same result uses.
- Check the data in an issue against the OEIS entry and against your own enumeration before you
  plan a proof: the issue for OEIS A091468 (#1474) quoted the diagonal `1, 4, 13, 50, 187`, while the
  entry and the objects give `1, 4, 10, 28, 76, 238`; say so in the PR. Also read the entry's
  current history: a formula still called a conjecture in the paper may since have been marked
  "proved" in the OEIS (A091468, August 2026), which makes the statement `research solved` and
  the earlier proof an `independently-proves` source.

## 3. Scaffold

```bash
palomar-kit init my-proof --name MyProof --title "…" \
  --mathlib-from <project with a built Mathlib> --git-author "Name <email>"
```

On APFS (macOS) the Mathlib build is cloned with `cp -c -R`: seconds, no extra disk space.
The project gets `Challenge.lean`, `Solution.lean`, `MyProof/Basic.lean`, `comparator.json`,
a `formalization.yaml` v0.4 template (every `TEMPLATE:` value must be replaced), `ci.yml`
(build with `--wfail`, axiom audit, sandboxed `lake comparator`) and `palomar-preflight.yml`
(Palomar's reusable workflow, pinned to a full commit).

## 4. Writing the statement and proof

- **Challenge.lean** is the audited surface (≤ 1,000 lines, ≤ 100 KiB). For a
  formal-conjectures target, copy the upstream definitions and theorem statements
  **verbatim, with the same names and namespaces**, so the link is the identity.
- Put the proof in the library under a **different namespace** (e.g. `CliqueTransversal`)
  with definitions whose bodies equal the Challenge's. Then **Solution.lean** restates the
  Challenge definitions verbatim and proves each theorem by `fun … => Library.thm …`
  (definitional unfolding bridges the two copies).
- Every file starts with `module`; use `public import` and `@[expose] public section`.
- Keep proofs version-robust: prefer imports that exist in both the Palomar toolchain and
  the upstream one (e.g. `Mathlib.Analysis.Real.Sqrt` gives `ℝ` and `√` on v4.33–v4.36,
  while `Mathlib.Data.Real.Basic` is deprecated on v4.36), and avoid tactics deprecated in
  one of them (`push_neg` warns on v4.36; write the contrapositive by hand). v4.36 also
  deprecates `if_pos`, `if_neg`, `dif_pos`, `dif_neg` and `ite_cond_eq_true/false`, and their
  replacements (`ite_eq_left`, `ite_eq_right`, …) do not exist on v4.33: write
  `simp only [h, ↓reduceIte]` (`↓reduceDIte` for `dite`), or prove one unfolding lemma such as
  `a_of_ne_zero : n ≠ 0 → a n = …` and rewrite with it. `Even 0` is `Even.zero` (there is no
  `even_zero`).
- **Counting sequences: define them by the objects.** `a n := {t : T n | P t}.ncard` is a faithful
  definition; a recurrence or a generating function is a theorem. Write the objects as an
  explicit `Finset` by recursion on a fuel argument `k` (structural recursion evaluates in the
  kernel, well-founded recursion does not), prove `t ∈ objects k s ↔ P t` for `#s ≤ k`, and get
  the first terms with `rw [a_eq_card]; decide +kernel`, from the definition and without the
  recurrence (OEIS A080795: 128 trees in 2.9 s of kernel time, 32 ordered partitions in 0.2 s). The
  explicit set also gives the recurrence, through `Finset.card_biUnion` and
  `Finset.sum_powerset_apply_card`.
- **Unlabeled objects: count a quotient, and prove the other description.** For objects up to
  rotation, `Cycle α` (lists up to rotation) with `Set.ncard` is a faithful and computable
  definition; the explicit set is `(objects.map (↑)).toFinset`, which `decide +kernel` evaluates
  (OEIS A091468: 4374 lists of tentacles for `n = 4`). If the literature defines the objects as
  isomorphism classes of labeled structures (functional digraphs), state that as a second
  definition, `Nat.card (Quot Isomorphic)`, and prove that both give the same numbers, so that the
  choice of encoding is itself checked.
- **Two copies of a structural recursion are not unified by default.** Smart unfolding does not
  unfold a structural recursion on a variable, so `Solution.a` and `Library.a` with equal bodies
  do not match when `a` uses one. Prove the equality once and transport along it:

  ```lean
  set_option smartUnfolding false in
  theorem a_eq : a = Library.a := rfl

  theorem main (n : ℕ) : a (2 * n) = 2 ^ n * b (2 * n) := a_eq ▸ Library.main n
  ```

- **Upstream files:** besides `CONTRIBUTING.md`, read the `README.md` of the directory.
  `FormalConjectures/OEIS/README.md` asks for a title after the OEIS entry, no `A123456:` prefix
  in the docstring of `def a`, the conjecture quoted verbatim, and term theorems named `a_0`,
  `a_1`, …. Generate the Challenge and the upstream file from one source of definitions and
  statements, so that the shared text stays identical.
- Prototype with a scratch file that imports only the Mathlib modules you need and
  `lake env lean -DElab.async=false File.lean` (seconds). `import Mathlib` costs minutes
  and gigabytes on a small machine.

## 5. Local checks

```bash
palomar-kit check            # static: sources, comparator.json, toolchain, manifest, metadata, workflows
palomar-kit check --full     # + serial --wfail build, pp.all identity, axioms, lake comparator
```

- **pp.all identity** lists every declaration of the Challenge module (with a Lean
  metaprogram), prints definitions and compared theorem types with `pp.all` in both
  modules and diffs them. A difference means Comparator will reject: usually an import
  changed how something elaborates (instances, coercions).
- **lake comparator** uses the toolchain's own comparator with the NanoDa and con-ron
  kernels, as Palomar does. It needs bubblewrap (Linux). On macOS add `--no-sandbox` for
  your own trusted project only; the CI job runs the sandboxed version.

## 6. Proofs by computation: benchmark the three kernels before enumerating

Palomar permits only `propext`, `Classical.choice` and `Quot.sound`, and Comparator replays every
proof in the Lean kernel and in the external kernels NanoDa and con-ron. `native_decide` adds the
axiom `Lean.ofReduceBool`, so a finite check must be a *kernel* computation (`decide`,
`decide +kernel`, `rfl` on a `Bool`/`Nat` function). Kernel arithmetic is orders of magnitude
slower than compiled code, and con-ron is the slowest of the three. **Never start a large
enumeration before a small three-kernel benchmark:**

1. Write the inner step of the search as a function, and a scratch Palomar project (`palomar-kit
   init`) whose Solution proves one benchmark instance by `decide` (or `rfl`) at about 1/1000 to
   1/100 of the full size, e.g. `bench 17000 = v` where `bench n` runs `n` evaluations.
2. Run `palomar-kit check --full --no-sandbox` on it, then time each part separately:
   elaboration (the build), the Lean kernel alone, and NanoDa and con-ron (`lake comparator
   --config` with a copy of `comparator.json` whose `external_kernels` lists one kernel at a
   time), plus the peak memory of each process (`/usr/bin/time -l` on macOS, `-v` on Linux).
3. Extrapolate linearly in the number of evaluations, not of candidates, and compare with the
   budget: Palomar's CI and an 8 GB machine allow minutes per kernel and a few GB, not hours.
   If it does not fit, shrink the search mathematically first (symmetry, compression,
   meet-in-the-middle) and benchmark again, or choose another target. Do not "just try" the
   full run: the Lean kernel can push the machine into swap long before it finishes.

Measured on an 8 GB Mac (Lean v4.36.0) for Williamson matrices of order 35 (formal-conjectures
`HadamardConjecture.variants.williamson_35`): 17,000 evaluations of a 35-bit periodic
autocorrelation (popcount of `a xor rot a t`) took about 2 s to elaborate, about 5 s in the Lean
kernel, 1 s more in NanoDa and 7 s more in con-ron (about 4·10⁴ `Nat` operations per second).
At 170,000 evaluations the Lean kernel grew past 3.4 GB and started swapping. Even after
symmetry and compression the search needs millions of pair checks, so the target was dropped
after the benchmark, before any large run.

Measured for OEIS A000224 (`OeisA224.conjecture.variants.prime_mul_prime`, same machine): a search
written as `(List.range 32).all fun u ↦ (List.range 961).all fun v ↦ …` (30,752 pairs) took
2.5 s to elaborate, and a standalone `lake comparator` run took 14.1 s with the Lean kernel only,
14.2 s with NanoDa and 25.7 s with con-ron (about 12 s of each run is export and loading).
Enumerating the divisors `v > u` of `4u(u − 1)` through their cofactors
`w = 4u(u − 1)/v < 4(u − 1)` left 1,860 pairs: 0.9 s, 12.4 s, 12.9 s and 17.6 s. Lessons:

- State the search as nested `List.range … |>.all` and prove it with `decide +kernel`; the same
  search phrased as `∀ u < 32, ∀ v < 961, …` did not finish in 9 minutes.
- Shrink the range with the arithmetic first: a divisibility `v ∣ c` is cheapest as a loop over
  cofactors below a bound, not as a scan over `v`.
- To read one instance back, `simp only [List.all_eq_true, List.mem_range]` and then
  `Bool.or_eq_true, decide_eq_true_eq, bne_iff_ne`. Keep a hypothesis that would rewrite a
  guard to `¬True` out of that simp set and leave it to `omega`, which ignores any hypothesis
  containing `True`.

## 7. type_of% transfer to formal-conjectures

The Palomar repository and formal-conjectures pin different Lean versions, so the library
is recompiled inside formal-conjectures:

```bash
palomar-kit typeof --lib Lib/Defs.lean --lib Lib/Main.lean \
  --upstream-import 'FormalConjectures.ErdosProblems.«611»' \
  --pair 'Erdos611.erdos_611.variants.bollobas_erdos=CliqueTransversal.bollobas_erdos' \
  -o TypeOfTransfer.lean --run --upstream-root <formal-conjectures checkout>
```

List `--lib` files in dependency order. The files are concatenated with module boundaries
kept: each file's `@[expose] public section` becomes a plain `section`, scopes a file leaves open
are closed at its end, and a `universe` name already declared in an enclosing scope (several
files with top-level `universe u`) is dropped with a `/- palomar-kit typeof: … -/` marker, so the
generated file needs no hand edits. Each pair becomes
`theorem transfer_i : type_of% @Upstream := @Local`, and `#print axioms` must show only
`propext`, `Classical.choice`, `Quot.sound`. Build the upstream module first
(`lake build 'FormalConjectures.ErdosProblems.«611»'`, one process). Do not commit the
generated file upstream; paste it into the PR description instead. `--run` reports errors and
axioms only; to see warnings, run `lake env lean` on the generated file yourself. Expect exactly
one: the style lint for the missing module docstring of the generated file, because the
libraries' module docstrings are turned into plain comments.

If a definition uses a structural recursion, `@Local` does not have the type `type_of% @Upstream`
up to the default unfolding. Add a last `--lib Bridge.lean` (it is concatenated after the upstream
import, so it may name upstream declarations) and pair with its theorems, for example
`--pair 'OeisA80795.conjecture=Bridge.conjecture'`:

```lean
namespace Bridge
set_option smartUnfolding false in
theorem a_eq : OeisA80795.a = StephanMinimax.a := rfl
theorem conjecture : type_of% @OeisA80795.conjecture := fun n ↦ a_eq ▸ StephanMinimax.a_two_mul n
end Bridge
```

## 8. Publish (each step needs the user's go-ahead)

1. Push; wait for `CI` and `Palomar preflight` to pass (Palomar requires a passing preflight).
2. Submit: in the browser at https://submit.palomar-registry.org/ (the user signs in), or
   `palomar-kit submit --repo owner/name --commit <sha> --relationship maintainer`
   (prompts; `--yes` only after the user agreed to these exact values; `--dry-run` previews).
3. `palomar-kit status --watch` polls at the protocol's pace (60 s while running, 300 s while
   awaiting review). Then `palomar-kit review`, show it to the user, fix requested changes
   in a new commit if needed, and register only on their instruction. `status`, `review`,
   `register` and `withdraw` act on the latest saved submission, or on the one named by a
   positional id (`palomar-kit status bd7au0f7wamg`) or `--id`.
4. formal-conjectures PR: add
   `formal_proof using lean4 at "https://palomar-registry.org/entry.html?id=PALOMAR-…&version=1"`
   to the `@[category research solved, …]` attribute (the `formal_proof_palomar` linter
   requires a Palomar entry link), build the file with `lake --wfail build '<Module>'`,
   and include the transfer block and `#print axioms` output in the PR body.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Mathlib is not built` | run init with `--mathlib-from`, or `lake exe cache get` (downloads) |
| `other lean process(es) running` | wait; do not run two Lean jobs on 8 GB |
| pp.all difference | make the Challenge and Solution imports elaborate the same; compare the printed terms |
| comparator `skip` on macOS | `--no-sandbox` locally; CI runs the sandbox |
| `gh token has no gist scope` | `gh auth refresh -s gist`, or submit in the browser |
| submit 429 / 503 | wait for the reported retry time; do not loop |
| review 404 | the review or its digest is not recorded yet; poll later |
| `decide` proof: Lean kernel memory explodes, comparator takes minutes | benchmark the three kernels at small size and extrapolate (section 6); never `native_decide` |
| type mismatch between two definitions with equal bodies (Solution, or `typeof --run`) | a structural recursion under the definition; prove `a = Library.a` by `rfl` with `smartUnfolding` off (sections 4 and 7) |
| Palomar preflight rejects `request_id` | it must be exactly 12 lowercase letters or digits (`preflight795`) |
| `a universe level named 'u' has already been declared` in a typeof file | upgrade to palomar-lean-kit ≥ 0.2.0, which declares each universe once |
| `omega could not prove the goal` after reading a `decide` instance back with `simp only` | a guard became `¬True`; keep its hypothesis out of the simp set and give it to `omega` |
| a Lean step takes many times its CPU time (compare `ps -o time,etime`) | the machine is swapping or went to sleep: close large applications, keep the machine awake, and run nothing else |
