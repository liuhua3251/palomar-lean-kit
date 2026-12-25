# Changelog

## 0.4.0 (2026-12-25)

- `ci-check [--fast | --full]`: new CI-ready verification command combining all static checks
  with Lean proof-hygiene scanning (rejects `sorry`, `admit`, `native_decide`, and standalone
  `axiom` outside `Challenge.lean` using comment/string-aware scanning), secret/private-email
  scanning, GitHub Actions workflow annotations (`--github-annotations`), and Markdown
  `$GITHUB_STEP_SUMMARY` reports.
- `action.yml`: composite GitHub Action wrapping `palomar-kit ci-check` (`directory`, `mode`,
  `no-sandbox`).
- `extract-fc SOURCE [--theorem NAME] [--fc-root PATH] [-o DIR] [--dry-run] [--json]`: extract
  Lean v4.36.0 `Challenge.lean`, `Solution.lean` stub, and `comparator.json` directly from a
  `formal-conjectures` `.lean` file, stripping upstream attributes/imports, keeping transitively
  referenced helper definitions, scanning `FormalConjecturesForMathlib/` when `--fc-root` is given,
  and suggesting minimal Mathlib imports.
- Tests: fixed `tests/test_api_submit.py` interactive PTY hang by mocking non-TTY `sys.stdin`, plus
  added `tests/test_ci_check.py` (16 tests) and `tests/test_extract_fc.py` (13 tests).

## 0.3.1 (2026-12-24)

- README: expanded the showcase to seven live Palomar Registry entries, adding
  `liuhua3251/erdos-1127-davies` (`PALOMAR-2026-12-20-000011`, Erdős Problem 1127 / Davies's
  1972 theorem under CH, 7 modules, 1,560 lines).

## 0.3.0 (2026-12-14)

- `PalomarClient`: read-only `GET` requests now retry transient transport errors (`URLError`,
  `HTTPException`, `ssl.SSLError`, `TimeoutError`, `ConnectionResetError`) and HTTP 5xx
  responses with exponential backoff (configurable `retries`, `backoff`, and `sleep`). Non-idempotent
  `POST` requests and HTTP 4xx errors are never retried.
- `status --all [--live] [--json]`: summarize all saved submissions from the local store with
  tokens redacted, or query Palomar for each submission's live status when `--live` is passed.
- README: the showcase now includes all six live Palomar Registry IDs (`PALOMAR-2026-12-03-000031`,
  `000032`, `000033`, `000007`, `000055`, `000056`), adding `oeis-a000224-ordowski` (OEIS A000224),
  `oeis-a080795-minimax-trees` (OEIS A080795) and `oeis-a091468-alternating-octopi` (OEIS A091468).
- Agent skill: Lean v4.36 deprecates `if_pos`, `if_neg`, `dif_pos` and `dif_neg`, and how to write
  library code that compiles without warnings on both v4.33 and v4.36; three-kernel timings of
  a kernel search before and after pruning it by cofactor enumeration (OEIS A000224); overlapping
  open PRs and open-math-agents reduction trees in the prior-work check; the one expected
  warning of a generated `typeof` file.
- Agent skill: counting sequences defined by the objects that they count, with a verified explicit
  enumeration for the first terms (OEIS A080795); the `smartUnfolding` bridge between two copies of
  a structural recursion, in `Solution.lean` and in a `typeof` file; proofs for sequences given by
  formulas in the prior-work check; the conventions of `FormalConjectures/OEIS/README.md`; the
  length of the preflight `request_id`.
- Agent skill: check an issue's data against the OEIS entry and its current history (OEIS A091468);
  unlabeled objects as a `Cycle` quotient counted with `Set.ncard`, with a second definition by
  isomorphism classes proved equivalent.

## 0.2.0 (2026-12-01)

- `typeof`: concatenated library files keep their module boundaries. A `universe` name that is
  already declared in an enclosing scope is dropped (several files with a top-level
  `universe u` used to fail with "a universe level named `u` has already been declared");
  `@[expose] public section` becomes a plain `section`, and scopes a file leaves open are
  closed at its end. Comments, doc comments and strings are skipped when scopes are read.
- `status`, `review`, `register` and `withdraw` accept the submission id as an optional
  positional argument (`palomar-kit status bd7au0f7wamg`), as well as `--id`; two different ids
  are an error. The printed next steps name the submission.
- `status --json` prints only JSON (the "read the review" hint is no longer appended).
- Agent skill: benchmark the Lean, NanoDa and con-ron kernels at small size before any proof by
  large enumeration without `native_decide` (data from the Williamson order-35 test).
- README: the showcase covers erdos-611, erdos-531 and erdos-623.

## 0.1.0

- First release: `init`, `cache`, `check`, `typeof`, `collide`, `search`, `submit`, `status`,
  `review`, `register`, `withdraw`, `submissions`, `doctor`, and the `palomar-lean` agent skill.
