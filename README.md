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

## Showcase: `erdos-611-clique-transversal`

[liuhua3251/erdos-611-clique-transversal](https://github.com/liuhua3251/erdos-611-clique-transversal)
proves both `research solved` variants of Erdős Problem 611 (the Bollobás–Erdős
clique-transversal threshold). It was built with this workflow, and these are real runs of
the kit on an 8 GB Apple Silicon Mac:

| Step | Result |
|---|---|
| `collide erdos_611` | formal-conjectures #6816 (statement only), and two unregistered aggregator proofs flagged for review |
| `init … --mathlib-from <v4.36.0 project>` | 7.3 GB Mathlib build reused by APFS clone in **21.8 s**, free disk space unchanged |
| `check --full --no-sandbox` | **11/11 passed in 204 s**: serial `--wfail` build of 7 modules, pp.all identity of 5 definitions and 2 theorem types, axioms `[propext, Classical.choice, Quot.sound]`, `lake comparator` accepted by NanoDa, con-ron and Lean |
| `typeof --run` in formal-conjectures (Lean v4.33.1) | both upstream declarations proved, standard axioms only |
| GitHub | `CI` and `Palomar preflight` green on the submitted commit |

## Commands

| Command | What it does |
|---|---|
| `doctor` | RAM and swap, `lake`/`lean`/`elan`, bubblewrap, `gh` authentication and scopes |
| `cache list` / `cache clone` | find built Mathlib checkouts; clone `.lake/packages` (APFS `cp -c`, Linux `--reflink=auto`) |
| `init DIR --name N [--mathlib-from P]` | PalomarTemplate layout: Challenge/Solution, library, `comparator.json`, `formalization.yaml` v0.4, `ci.yml`, `palomar-preflight.yml`, Apache-2.0 `LICENSE`, `lake-manifest.json` matching the reused cache |
| `check [--full]` | module headers, 10,000-line and Challenge 1,000-line/100 KiB limits, symlinks, `comparator.json` rules, toolchain ≥ v4.35.0-rc2, Mathlib/toolchain alignment, `formalization.yaml` fields and `TEMPLATE` leftovers, preflight pinning; with `--full`: serial build, pp.all identity, axiom audit, `lake comparator` with NanoDa and con-ron |
| `typeof` | generate (and with `--run` compile) a `type_of%` transfer file inside the upstream repository |
| `collide TERMS…` | three prior-work checks: Palomar Registry, formal-conjectures PRs/issues, aggregator trees and code search |
| `search QUERY` | read-only Palomar Registry search |
| `submit` | the five-step `gh` protocol of [`llms.txt`](https://submit.palomar-registry.org/llms.txt): intake → verification tag → secret gist → verify → cleanup |
| `status [--watch]` · `review` | submission state at the protocol's polling pace; the private review and its digest |
| `register --review-sha256 D` | permanent registration, only for a review you have read, with an explicit confirmation |
| `withdraw` · `submissions` | withdraw; list saved submissions (tokens redacted) |

All commands take `--help`; `check`, `collide`, `search` and `status` take `--json`.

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
- **跨版本对齐**：`palomar-kit typeof --run` 把你的证明库拼成一个普通 Lean 文件放进 formal-conjectures 编译，证明 `type_of% @上游声明`。
- **无浏览器提交**：`palomar-kit submit` 实现官方 5 步 `gh` 协议。token 以 0600 权限保存，绝不打印；轮询节奏按官方要求。`register` 必须先看过审稿意见并手动输入 `REGISTER`，绝不自动注册。
- **Agent Skill**：`skills/palomar-lean/SKILL.md` 可直接放进 `~/.claude/skills/`，教 Agent 按上面的流程做事，并遵守“上游操作先问人”的规矩。
- **真实案例**：[`erdos-611-clique-transversal`](https://github.com/liuhua3251/erdos-611-clique-transversal) 就是用这套流程做的。实测 `check --full` 11 项全过，用时 204 秒；`typeof` 在 formal-conjectures（v4.33.1）里两条都证通。
