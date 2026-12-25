# palomar-lean-kit

[![tests](https://github.com/liuhua3251/palomar-lean-kit/actions/workflows/tests.yml/badge.svg)](https://github.com/liuhua3251/palomar-lean-kit/actions/workflows/tests.yml)
[![python](https://img.shields.io/badge/python-3.9%2B-3776ab)](pyproject.toml)
[![dependencies](https://img.shields.io/badge/dependencies-none%20(stdlib%20only)-brightgreen)](pyproject.toml)
[![Lean](https://img.shields.io/badge/Lean-%E2%89%A5%20v4.35.0--rc2-0052cc)](https://github.com/PalomarRegistry/PalomarSubmission/blob/main/toolchains.json)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**From a `research solved` statement in formal-conjectures to a registered
[Palomar](https://palomar-registry.org/) entry, on an 8 GB laptop.**
`palomar-kit` scaffolds Palomar-ready Lean 4 repositories, reuses an existing Mathlib
build in seconds, runs the registry's checks locally one Lean process at a time,
writes the `type_of%` transfer check for
[google-deepmind/formal-conjectures](https://github.com/google-deepmind/formal-conjectures),
and drives Palomar's official no-browser submission protocol. Pure Python standard
library, a POSIX launcher, and an agent skill (`SKILL.md`) for Claude Code, Codex and other
coding agents.

```mermaid
flowchart LR
    A["collide<br/>Palomar · formal-conjectures · aggregators"] --> B["init<br/>template + APFS clone of Mathlib"]
    B --> C["write Challenge / Solution"]
    C --> D["check --full<br/>serial build · pp.all · axioms · comparator"]
    D --> E["typeof --run<br/>type_of% in formal-conjectures"]
    E --> F["push: CI + Palomar preflight"]
    F --> G["submit<br/>5-step gh protocol"]
    G --> H["status · review"]
    H -->|"the human decides"| I["register"]
    I --> J["@[formal_proof] PR"]
```

## Quick start

```bash
git clone https://github.com/liuhua3251/palomar-lean-kit && cd palomar-lean-kit
python3 -m pip install --user .        # or skip installing: use ./bin/palomar-kit
palomar-kit init ../my-proof --name MyProof --mathlib-from ~/some/project/with/built/mathlib
```

Then `cd ../my-proof && palomar-kit check --full` (add `--no-sandbox` on macOS).

## Showcase

Seven repositories (four Erdős problems, OEIS A000224, OEIS A080795 and OEIS A091468) have been
formalized end to end with this workflow, all on an 8 GB Apple Silicon Mac. Each repository proves statements of
formal-conjectures, or of a branch prepared for it, verbatim (same names, types and definitions).
Apart from the statement of record `Challenge.lean`, whose `sorry` placeholders Palomar requires,
there is no `sorry` and no `native_decide`, and the proofs use only the axioms `propext`,
`Classical.choice` and `Quot.sound`:

| Repository | Mathematics | Statements proved (`Challenge.lean`) | Lean code | Palomar Registry |
|---|---|---|---|---|
| [liuhua3251/erdos-611-clique-transversal](https://github.com/liuhua3251/erdos-611-clique-transversal) | Graph theory: the Bollobás–Erdős clique-transversal threshold $n + 3 - 2\sqrt n$ and the extremal graph (complement of the corona of $K_m$) showing it is sharp | `Erdos611.erdos_611.variants.bollobas_erdos`<br>`Erdos611.erdos_611.variants.bollobas_erdos_sharp` | 7 modules, 890 lines | [PALOMAR-2026-12-07-000033](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-07-000033&version=1) |
| [liuhua3251/erdos-531-folkman-lower-bound](https://github.com/liuhua3251/erdos-531-folkman-lower-bound) | Ramsey theory / additive combinatorics: Folkman's theorem and the Erdős–Spencer lower bound $F(k) \ge 2^{c k^2/\log k}$ (with $c = 1/100$) | `Erdos531.erdos_531.variants.folkman`<br>`Erdos531.erdos_531.variants.erdos_spencer` | 9 modules, 1,054 lines | [PALOMAR-2026-12-03-000031](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-03-000031&version=1) |
| [liuhua3251/erdos-623-erdos-hajnal](https://github.com/liuhua3251/erdos-623-erdos-hajnal) | Set theory: the Erdős–Hajnal set-mapping theorem — for $\aleph_0 \le \lvert X\rvert < \aleph_\omega$ some $f$ on finite subsets has $f(A) \notin A$ and no infinite independent set | `Erdos623.erdos_623.variants.lt_aleph_omega` | 6 modules, 548 lines | [PALOMAR-2026-12-08-000007](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000007&version=1) |
| [liuhua3251/oeis-a000224-ordowski](https://github.com/liuhua3251/oeis-a000224-ordowski) | Number theory: closed forms for the number $a(n)$ of squares mod $n$ at prime powers, and Ordowski's conjecture ($n^2 \equiv 1 \pmod{a(n)(a(n)-1)}$ exactly for odd primes) for even $n$, prime powers and products of two distinct primes; the last case ends with a `decide +kernel` search over 1,860 pairs | `OeisA224.a_prime`, `OeisA224.a_prime_pow`, `OeisA224.a_two_pow`<br>`OeisA224.conjecture.variants.odd_prime`, `….even`, `….prime_pow`, `….prime_mul_prime` | 6 modules, 833 lines | [PALOMAR-2026-12-08-000056](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000056&version=1) |
| [liuhua3251/oeis-a080795-minimax-trees](https://github.com/liuhua3251/oeis-a080795-minimax-trees) | Enumerative combinatorics: Conjecture 85 of R. Stephan's list (2004), $a(2n) = 2^n b(2n)$ for the number $a(n)$ of minimax trees (A080795) and the number $b(n)$ of ordered partitions into odd parts (A006154), both defined by the objects that they count, with their recurrences and the generating function $1/(1 - \sinh x)$ as theorems. As of December 2026 the identity is still listed as a conjecture in the paper and in the OEIS | `OeisA80795.conjecture`, `….conjecture.variants.egf`<br>`OeisA80795.a_succ`, `….b_succ`, `….b_egf`, `….a_initial_values`, `….b_initial_values` | 8 modules, 1,280 lines | [PALOMAR-2026-12-07-000032](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-07-000032&version=1) |
| [liuhua3251/oeis-a091468-alternating-octopi](https://github.com/liuhua3251/oeis-a091468-alternating-octopi) | Enumerative combinatorics: Conjecture 86 of R. Stephan's list (2004), $a(n) = 3 b(n) - 2$ for the number $a(n)$ of unlabeled alternating octopuses with $n$ black and $n$ white nodes (A091468) and the number $b(n)$ of necklaces (A003239), both defined by the objects that they count (octopuses also as isomorphism classes of functional digraphs, proved equivalent); the whole table A091467, its generating function and the necklace formula are theorems, proved from the octopuses by closed walks and Burnside's lemma. Since August 2026 the OEIS lists the formula as proved by Y. Xu from the generating function | `OeisA91468.conjecture`, `….conjecture.variants.divisor_sum`<br>`OeisA91468.octopuses_formula`, `….octopuses_eq_zero`, `….generating_function`, `….b_formula`, `….octopuses_eq_card_quot`, three `…_initial_values` | 12 modules, 3,116 lines | [PALOMAR-2026-12-08-000055](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000055&version=1) |
| [liuhua3251/erdos-1127-davies](https://github.com/liuhua3251/erdos-1127-davies) | Set theory / discrete geometry: Davies's theorem (1972) — assuming the continuum hypothesis ($\mathfrak{c} = \aleph_1$), the Euclidean plane $\mathbb{R}^2$ can be partitioned into countably many sets each having pairwise distinct distances, via an $\omega_1$-filtration of countable square-root-closed subfields | `Erdos1127.erdos_1127.variants.davies` | 7 modules, 1,560 lines | [PALOMAR-2026-12-20-000011](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-20-000011&version=1) |

Line counts are `wc -l` over every tracked `.lean` file:

| Repository | `Challenge` / `Solution` | Library files (lines) | Library theorems used by `Solution` |
|---|---|---|---|
| erdos-611 | 106 / 79 | `Erdos611` 31: `Defs` 60, `Exchange` 292, `Threshold` 117, `Sharp` 205 | `CliqueTransversal.bollobas_erdos`, `CliqueTransversal.bollobas_erdos_sharp` |
| erdos-531 | 89 / 65 | `Erdos531Folkman` 35: `Defs` 49, `Folkman` 218, `SubsetSums` 162, `Counting` 205, `Arithmetic` 176, `LowerBound` 55 | `Folkman.folkman`, `Folkman.erdos_spencer` |
| erdos-623 | 61 / 56 | `Erdos623ErdosHajnal` 32: `Pointing` 156, `Encoding` 183, `Main` 60 | `SetMapping.lt_aleph_omega` |
| oeis-a000224 | 92 / 85 | `OeisA224Ordowski` 31: `Basic` 90, `PrimePow` 336, `Ordowski` 199 | `SquaresMod.a_prime`, `SquaresMod.a_prime_pow`, `SquaresMod.a_two_pow`, `SquaresMod.ordowski_odd_prime`, `SquaresMod.ordowski_even`, `SquaresMod.ordowski_prime_pow`, `SquaresMod.ordowski_prime_mul_prime` |
| oeis-a080795 | 133 / 124 | `StephanMinimax` 35: `Trees` 263, `OrderedPartitions` 200, `Egf` 267, `Identity` 166, `Values` 92 | `StephanMinimax.a_two_mul`, `StephanMinimax.a_two_mul_eq_coeff`, `StephanMinimax.a_succ`, `StephanMinimax.b_succ`, `StephanMinimax.b_egf`, `StephanMinimax.a_initial_values`, `StephanMinimax.b_initial_values` |
| oeis-a091468 | 192 / 167 | `StephanOctopi` 43: `Defs` 84, `Burnside` 177, `Words` 468, `Cut` 413, `Count` 206, `Series` 381, `GeneratingFunction` 135, `Digraphs` 613, `Values` 237 | `StephanOctopi.a_eq`, `StephanOctopi.a_eq_sum`, `StephanOctopi.mul_octopuses_add`, `StephanOctopi.octopuses_eq_zero`, `StephanOctopi.coeff_sum_log`, `StephanOctopi.mul_b`, `StephanOctopi.octopuses_eq_card_quot`, `StephanOctopi.a_initial_values`, `StephanOctopi.b_initial_values`, `StephanOctopi.octopuses_initial_values` |
| erdos-1127 | 54 / 54 | `Erdos1127Davies` 6: `SqrtSubfield` 217, `Geometry` 428, `Coloring` 722, `Main` 79 | `Davies.decomposable_two` |

What the kit reported on these repositories (Lean/Mathlib v4.36.0 for the Palomar checks):

| Step | erdos-611 | erdos-531 | erdos-623 | oeis-a000224 | oeis-a080795 | oeis-a091468 | erdos-1127 |
|---|---|---|---|---|---|---|---|
| Prior-work check | `collide erdos_611`: formal-conjectures #6816 (statement only) and two unregistered aggregator proofs, flagged and recorded as `independent` | a lean-genius proof of Folkman's theorem for a variant definition (Erdős–Spencer not proved), found after the proof was written; recorded as `independent` | no earlier formal proof (one aggregator only states the theorem as an axiom) | `collide OeisA224 A000224 Ordowski`: open formal-conjectures #8773 (two of the cases proved in-repo, the two-prime-factor case stated with an informal proof) and sorry-free proofs of all four cases in an open-math-agents reduction tree, flagged and recorded as `independent` | two public Lean proofs of November 2026 for the sequences given by their recurrences (Kazeshima/solved-problems) and by their generating functions (open-math-agents); neither defines trees or partitions; recorded as `independent` | `collide A091468 91468 1474`: no Lean file for A091468 or A091467 anywhere; issue #1474 unclaimed; the OEIS entry already refers to a written proof (Xu, Zenodo 2026, from the generating function), recorded as `independently-proves`; the issue's diagonal `1, 4, 13, 50, 187` does not match the OEIS data `1, 4, 10, 28, 76, 238`, which the definitions reproduce | zero open PRs for `davies` and zero Palomar entries; `lean-genius` asserts an axiom; `plby/lean-proofs` proves a different formulation (`independent`) |
| `init` | `--mathlib-from`: 7.3 GB Mathlib build reused by APFS clone in **21.8 s**, free disk space unchanged | scaffolded with `init` | scaffolded with `init` | `--mathlib-from`: APFS clone in 24 s | `--mathlib-from`: APFS clone | `--mathlib-from`: APFS clone | `--mathlib-from`: APFS clone in 24.8 s |
| `check --full --no-sandbox` | **11/11** in 204 s: `--wfail` build of 7 modules, `pp.all` identity of 5 definitions and 2 theorem types | **11/11**: build of 9 modules, `pp.all` identity of 3 definitions and 2 theorem types | **11/11**: build of 6 modules, `pp.all` identity of the theorem type; one `lake comparator` run 33–37 s, peak about 1.6 GB | **11/11**: build of 6 modules, `pp.all` identity of 1 definition and 7 theorem types; one `lake comparator` run 45–50 s, peak about 1.5 GB (kernel search timed before and after pruning, see the agent skill) | **11/11** (the build takes 63 s): build of 8 modules, `pp.all` identity of 6 definitions and 7 theorem types; one `lake comparator` run takes 17, 22 and 36 s of CPU time with Lean, NanoDa + Lean and con-ron + Lean (98–126 s of wall clock time, mostly paging), peak about 1.5 GB | **11/11**: build of 12 modules, `pp.all` identity of 9 definitions and 10 theorem types; one `lake comparator` run takes 25, 35 and 55 s of CPU time with Lean, NanoDa + Lean and con-ron + Lean (82–186 s of wall clock time, mostly paging), peak 1.5–2.1 GB | **11/11**: build of 7 modules (62 s), `pp.all` identity of 2 definitions and 1 theorem type |
| `lake comparator` kernels | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron | Lean, NanoDa, con-ron |
| `typeof --run` in formal-conjectures (v4.33.1) | both statements on `main` | both statements of PR [#8743](https://github.com/google-deepmind/formal-conjectures/pull/8743) | the statement of PR [#8764](https://github.com/google-deepmind/formal-conjectures/pull/8764) | all seven statements of branch `oeis-224`; the library compiles there without warnings | both statements of branch `oeis-80795` (issue [#1473](https://github.com/google-deepmind/formal-conjectures/issues/1473)), through a `Bridge.lean` with `smartUnfolding` off for two structural recursions | both statements of branch `oeis-91468` (issue [#1474](https://github.com/google-deepmind/formal-conjectures/issues/1474)); the whole library (about 2,700 lines) compiles there | `erdos_1127.variants.davies` on `main` (v4.33.1 shims in transfer file) |

Every `#print axioms` above is `[propext, Classical.choice, Quot.sound]`. The erdos-623 library
declares `universe u` in three files; since 0.2.0, `typeof` keeps such files valid when
concatenated (see the `typeof` row below).

## Commands

| Command | What it does |
|---|---|
| `doctor` | RAM and swap, `lake`/`lean`/`elan`, bubblewrap, `gh` authentication and scopes |
| `cache list` / `cache clone` | find built Mathlib checkouts; clone `.lake/packages` (APFS `cp -c`, Linux `--reflink=auto`) |
| `init DIR --name N [--mathlib-from P]` | PalomarTemplate layout: Challenge/Solution, library, `comparator.json`, `formalization.yaml` v0.4, `ci.yml`, `palomar-preflight.yml`, Apache-2.0 `LICENSE`, `lake-manifest.json` matching the reused cache |
| `check [--full]` | module headers, 10,000-line and Challenge 1,000-line/100 KiB limits, symlinks, `comparator.json` rules, toolchain ≥ v4.35.0-rc2, Mathlib/toolchain alignment, `formalization.yaml` fields and `TEMPLATE` leftovers, preflight pinning; with `--full`: serial build, pp.all identity, axiom audit, `lake comparator` with NanoDa and con-ron |
| `ci-check [--fast \| --full]` | CI-ready check combining static checks, Lean proof-hygiene scanning (`sorry`, `admit`, `native_decide`, standalone `axiom` outside `Challenge.lean`), secret/private-email scanning, `--github-annotations` (`::error`/`::warning`), and `$GITHUB_STEP_SUMMARY` Markdown tables |
| `extract-fc SOURCE` | extract Lean v4.36.0 `Challenge.lean`, `Solution.lean` stub, and `comparator.json` directly from a `formal-conjectures` `.lean` file (stripping upstream attributes/imports, supporting `--theorem`, `--fc-root` ForMathlib scanning, and `--dry-run`) |
| `typeof` | generate (and with `--run` compile) a `type_of%` transfer file inside the upstream repository; library files keep their own scopes, and duplicate `universe` declarations are dropped |
| `collide TERMS…` | three prior-work checks: Palomar Registry, formal-conjectures PRs/issues, aggregator trees and code search |
| `search QUERY` | read-only Palomar Registry search |
| `submit` | the five-step `gh` protocol of [`llms.txt`](https://submit.palomar-registry.org/llms.txt): intake → verification tag → secret gist → verify → cleanup |
| `status [ID] [--watch] [--all [--live]]` · `review [ID]` | submission state at the protocol's polling pace (`--all [--live]` summarizes all saved submissions); the private review and its digest |
| `register [ID] --review-sha256 D` | permanent registration, only for a review you have read, with an explicit confirmation |
| `withdraw [ID]` · `submissions` | withdraw; list saved submissions (tokens redacted) |

All commands take `--help`; `check`, `collide`, `search` and `status` take `--json`. Read-only `GET` requests automatically retry transient transport errors and HTTP 5xx responses with exponential backoff (never `POST` or 4xx). `ID` is a saved submission id (`palomar-kit status bd7au0f7wamg`, or `--id …`); without it the latest is used.

## GitHub Action (`action.yml`)

Use `palomar-lean-kit` as a composite GitHub Action in any Palomar Lean repository:

```yaml
- uses: liuhua3251/palomar-lean-kit@v0.4.0
  with:
    mode: fast          # or "full" (serial build + pp.all + axioms + comparator)
```

## Low-memory design

- Builds go **one module per `lake build` call**, in import order, with `LEAN_NUM_THREADS=1`
  on machines with ≤ 16 GiB, followed by a `lake --wfail build` replay.
- The kit refuses to start when another `lean` process is running, and refuses to let Lake
  compile Mathlib itself (which would start many processes) unless you pass
  `--allow-mathlib-build`.
- Lean helper scripts (declaration listing, `pp.all` printing, `#print axioms`) run through
  `lake env lean -DElab.async=false`, one after another.

## Safety

The submission client follows the protocol text closely:

- it never drives the browser sign-in; the `gh` path shows the repository, commit,
  comparator path and declared relationship and asks for confirmation (`--yes` is for agents
  whose human already agreed);
- it checks that the commit is pushed and that the Palomar preflight run for it passed;
- the verification tag and gist are deleted even when verification fails;
- the bearer token is stored under `~/.config/palomar-kit/submissions/` with mode 0600
  (directory 0700) and never printed;
- `status --watch` polls every 60 s while running and every 300 s while awaiting review;
- `register` refuses unless `review` has shown that exact digest, and asks you to type
  `REGISTER`.

## Agent skill

[`skills/palomar-lean/SKILL.md`](skills/palomar-lean/SKILL.md) teaches an agent the whole
workflow: the ground rules (one Lean process, no unapproved upstream actions, never
register on its own), the three prior-work checks, the verbatim-statement pattern, version-
robust proofs, `type_of%` transfers and the publishing steps.

```bash
mkdir -p ~/.claude/skills && cp -R skills/palomar-lean ~/.claude/skills/   # Claude Code
```

Other agents that read `SKILL.md` folders (for example Codex) can use the same directory.

## Development

```bash
python3 -m unittest discover -s tests          # or: python3 -m pytest tests
PALOMAR_KIT_IT_PROJECT=../erdos-611-clique-transversal PALOMAR_KIT_IT_NO_SANDBOX=1 \
  python3 -m unittest discover -s tests       # also runs the real Lean integration test
```

The suite uses a fake Palomar server and fake `gh`/`lake`/`lean` executables, so every
command is exercised without network access or Lean.

## Acknowledgements

The project template, `scripts/check-lean-sources.py`, `scripts/verify-comparator.sh` and
the `formalization.yaml` template come from
[PalomarRegistry/PalomarTemplate](https://github.com/PalomarRegistry/PalomarTemplate)
(Apache-2.0); the protocol is Palomar's
[`llms.txt`](https://submit.palomar-registry.org/llms.txt). See [NOTICE](NOTICE).
This project is not affiliated with Palomar or Google DeepMind. It was written with the help
of an AI coding agent (Claude Code).

---

## 中文说明

**一句话：** 从 formal-conjectures 里一个 `research solved` 命题，走到 Palomar 注册条目和 `@[formal_proof]` PR，全程能在 8GB 内存的笔记本上完成。

- **三件套防撞车**：`palomar-kit collide erdos_611` 同时查 Palomar 注册表、formal-conjectures 的 PR/Issue（自动补搜 `ErdosProblems/611`），以及 open-math-agents、plby 等聚合库的文件树和 GitHub 代码搜索。可疑项会标 `!`。
- **秒级脚手架**：`palomar-kit init` 按 PalomarTemplate 生成全套文件。加 `--mathlib-from` 时，在 macOS APFS 上用 `cp -c -R` 克隆本机已编好的 Mathlib，7.3GB 只要约 20 秒，不额外占磁盘。
- **本地全套预检**：`palomar-kit check --full` 逐个模块串行编译（`LEAN_NUM_THREADS=1`，检测到别的 lean 进程就拒绝启动），再依次做 `pp.all` 逐字比对 Challenge 与 Solution、`#print axioms` 只允许三条标准公理、`lake comparator` 三内核复核（macOS 没有 bubblewrap，加 `--no-sandbox`）。
- **跨版本对齐**：`palomar-kit typeof --run` 把你的证明库拼成一个普通 Lean 文件放进 formal-conjectures 编译，证明 `type_of% @上游声明`。拼接时保留每个文件自己的作用域：多个文件顶层各写一次 `universe u` 也不会再报“重复声明”（0.2.0 修复）。
- **无浏览器提交**：`palomar-kit submit` 实现官方 5 步 `gh` 协议。token 以 0600 权限保存，绝不打印；只读 `GET` 请求对瞬时网络异常与 HTTP 5xx 自动指数退避重试（绝不重试 `POST` 或 4xx）；`status --all [--live] [--json]` 可汇总全部已保存提交；轮询节奏按官方要求。`register` 必须先看过审稿意见并手动输入 `REGISTER`，绝不自动注册。`status`、`review`、`register`、`withdraw` 可直接带提交编号，例如 `palomar-kit status bd7au0f7wamg`（等同于 `--id`）。
- **Agent Skill**：`skills/palomar-lean/SKILL.md` 可直接放进 `~/.claude/skills/`，教 Agent 按上面的流程做事，并遵守“上游操作先问人”的规矩。其中记录了 Williamson 35 可行性测试的教训：禁用 `native_decide` 时，内核算术很慢（con-ron 约每秒 4×10⁴ 次 `Nat` 运算，17 万次求值就让 Lean 内核超过 3.4 GB 开始换页），所以大规模枚举之前必须先做小规模的三内核（Lean、NanoDa、con-ron）基准测试再外推。
### 真实案例

下面七个仓库（四个 Erdős 问题与 OEIS A000224、A080795、A091468）都是用这套流程在 8GB 内存的 Apple Silicon Mac 上完成的，并已全部注册到 Palomar Registry。每个仓库都逐字证明 formal-conjectures（或为它准备的分支）中的命题；除 Palomar 要求留 `sorry` 占位的命题文件 `Challenge.lean` 外零 `sorry`、不用 `native_decide`，只依赖 `propext`、`Classical.choice`、`Quot.sound` 三条标准公理；`check --full` 均 11 项全过（`lake comparator` 由 Lean、NanoDa、con-ron 三个内核复核），`typeof` 在 formal-conjectures（v4.33.1）里都证通。

| 仓库 | 数学内容 | 证明的命题（`Challenge.lean`） | Lean 代码 | Palomar 条目 |
|---|---|---|---|---|
| [liuhua3251/erdos-611-clique-transversal](https://github.com/liuhua3251/erdos-611-clique-transversal) | 图论：Bollobás–Erdős 团横截阈值 $n+3-2\sqrt n$，以及说明阈值不可降低的极值图（$K_m$ 冠图的补图） | `Erdos611.erdos_611.variants.bollobas_erdos`<br>`Erdos611.erdos_611.variants.bollobas_erdos_sharp` | 7 个模块，890 行（Challenge 106、Solution 79） | [PALOMAR-2026-12-07-000033](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-07-000033&version=1) |
| [liuhua3251/erdos-531-folkman-lower-bound](https://github.com/liuhua3251/erdos-531-folkman-lower-bound) | Ramsey 理论 / 加性组合：Folkman 定理与 Erdős–Spencer 下界 $F(k)\ge 2^{ck^2/\log k}$（取 $c=1/100$） | `Erdos531.erdos_531.variants.folkman`<br>`Erdos531.erdos_531.variants.erdos_spencer` | 9 个模块，1054 行（Challenge 89、Solution 65） | [PALOMAR-2026-12-03-000031](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-03-000031&version=1) |
| [liuhua3251/erdos-623-erdos-hajnal](https://github.com/liuhua3251/erdos-623-erdos-hajnal) | 集合论：$\aleph_0\le\lvert X\rvert<\aleph_\omega$ 上的 Erdős–Hajnal 集合映射定理 | `Erdos623.erdos_623.variants.lt_aleph_omega` | 6 个模块，548 行（Challenge 61、Solution 56） | [PALOMAR-2026-12-08-000007](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000007&version=1) |
| [liuhua3251/oeis-a000224-ordowski](https://github.com/liuhua3251/oeis-a000224-ordowski) | 数论：模 $n$ 平方剩余个数 $a(n)$ 在素数幂处的闭式公式，以及 Ordowski 猜想（$n^2\equiv 1 \pmod{a(n)(a(n)-1)}$ 当且仅当 $n$ 为奇素数）在 $n$ 为偶数、素数幂、两个不同素数之积时成立；最后一种情形以 `decide +kernel` 检验 1860 对收尾 | `OeisA224.a_prime` 等三条闭式<br>`OeisA224.conjecture.variants` 下 `odd_prime`、`even`、`prime_pow`、`prime_mul_prime` | 6 个模块，833 行（Challenge 92、Solution 85） | [PALOMAR-2026-12-08-000056](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000056&version=1) |
| [liuhua3251/oeis-a080795-minimax-trees](https://github.com/liuhua3251/oeis-a080795-minimax-trees) | 计数组合：R. Stephan 2004 年猜想列表第 85 号，$a(2n)=2^n b(2n)$，其中 $a(n)$ 是极小极大树个数（A080795），$b(n)$ 是奇分块有序划分个数（A006154）；两个数列都按所计数的对象定义，递推式与生成函数 $1/(1-\sinh x)$ 都作为定理证明。截至 2026 年 12 月，Stephan (2004) 与 OEIS A080795 仍把它列为猜想 | `OeisA80795.conjecture`、`….conjecture.variants.egf`<br>`OeisA80795` 下 `a_succ`、`b_succ`、`b_egf`、`a_initial_values`、`b_initial_values` | 8 个模块，1280 行（Challenge 133、Solution 124） | [PALOMAR-2026-12-07-000032](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-07-000032&version=1) |
| [liuhua3251/oeis-a091468-alternating-octopi](https://github.com/liuhua3251/oeis-a091468-alternating-octopi) | 计数组合：R. Stephan 2004 年猜想列表第 86 号，$a(n)=3b(n)-2$，其中 $a(n)$ 是 $n$ 黑 $n$ 白无标号交替章鱼图个数（A091468），$b(n)$ 是项链数（A003239）；同时按“触手循环”与“函数有向图同构类”定义并证等价，用闭游走与 Burnside 引理完整证明表 A091467、生成函数及项链公式 | `OeisA91468.conjecture`、`….conjecture.variants.divisor_sum` 及 8 条结构与初值定理 | 12 个模块，3116 行（Challenge 192、Solution 167） | [PALOMAR-2026-12-08-000055](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-08-000055&version=1) |
| [liuhua3251/erdos-1127-davies](https://github.com/liuhua3251/erdos-1127-davies) | 集合论 / 离散几何：Davies (1972) 定理 — 假设连续统假设 $\mathfrak{c}=\aleph_1$，欧氏平面 $\mathbb{R}^2$ 可划分为可数多个成对距离互异的集合，通过可数开方闭包子域的 $\omega_1$ 过滤证明 | `Erdos1127.erdos_1127.variants.davies` | 7 个模块，1560 行（Challenge 54、Solution 54） | [PALOMAR-2026-12-20-000011](https://palomar-registry.org/entry.html?id=PALOMAR-2026-12-20-000011&version=1) |

实测数据：erdos-611 的 `init --mathlib-from` 用 APFS 克隆 7.3GB Mathlib 只花 21.8 秒，`check --full` 用时 204 秒；erdos-623 单次 `lake comparator` 33–37 秒，峰值内存约 1.6GB。三个库里 `Solution` 调用的定理分别是 `CliqueTransversal.bollobas_erdos(_sharp)`、`Folkman.folkman` / `Folkman.erdos_spencer`、`SetMapping.lt_aleph_omega`；对应的上游命题分别在 formal-conjectures 的 `main`、PR #8743 和 PR #8764。oeis-a000224 的七条命题来自 `oeis-224` 分支；其中 pq 情形的内核搜索先做了三内核计时：原先 30752 对的写法在 con-ron 下单跑 comparator 25.7 秒，改成按余因子枚举的 1860 对后降到 17.6 秒（约 12 秒是导出开销），Lean 和 NanoDa 也都更快。oeis-a080795 的两条上游命题来自 `oeis-80795` 分支（Issue #1473），另外五条（两个递推式、一个生成函数、两组初始项）只在该仓库中；单跑一次 comparator 的 CPU 时间是 Lean 16.8 秒、加 NanoDa 22.0 秒、加 con-ron 36.0 秒，峰值内存约 1.5GB（机器当时在换页，实际用时 98–126 秒）。它的定义里有结构递归，`Solution.lean` 和 `typeof` 都要先在关掉 `smartUnfolding` 的情况下证明两份定义相等。
