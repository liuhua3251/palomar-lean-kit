# Changelog

## Unreleased

- README: the showcase adds oeis-a000224-ordowski (OEIS A000224, four repositories in all).
- Agent skill: Lean v4.36 deprecates `if_pos`, `if_neg`, `dif_pos` and `dif_neg`, and how to write
  library code that compiles without warnings on both v4.33 and v4.36; three-kernel timings of
  a kernel search before and after pruning it by cofactor enumeration (OEIS A000224); overlapping
  open PRs and open-math-agents reduction trees in the prior-work check; the one expected
  warning of a generated `typeof` file.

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
