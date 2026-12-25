"""Command-line interface: `palomar-kit <command>`."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import PALOMAR_MIN_TOOLCHAIN, PALOMAR_PIPELINE_COMMIT, STANDARD_AXIOMS, __version__
from . import api, checks, ci_check, collide as collide_mod, extract_fc as extract_fc_mod, leanrun, scaffold, typeof as typeof_mod, ui
from .util import (find_tool, human_bytes, low_memory_machine, run, swap_used_bytes,
                   total_memory_bytes)

EPILOG = "Docs: https://github.com/liuhua3251/palomar-lean-kit"


# --------------------------------------------------------------------------- init / cache

def cmd_init(args) -> int:
    try:
        report = scaffold.init_project(
            Path(args.directory), args.name, namespace=args.namespace, title=args.title,
            toolchain=args.toolchain, mathlib_from=Path(args.mathlib_from) if args.mathlib_from else None,
            relationship=args.relationship, pipeline_commit=args.pipeline_commit,
            git_author=args.git_author, git_init=not args.no_git, force=args.force)
    except scaffold.ScaffoldError as exc:
        ui.error(str(exc))
        return 2
    ui.ok(f"created {report.root} ({report.toolchain})")
    for name in report.files:
        print(f"    {name}")
    if report.cache_method:
        ui.ok(f"reused Mathlib from {report.cache_source} via {report.cache_method} "
              f"in {report.cache_seconds:.1f}s")
    for message in report.notes:
        ui.warn(message)
    print()
    print("Next:")
    print(f"  cd {report.root}")
    print("  palomar-kit check --full      # serial build, pp.all identity, axioms, comparator")
    return 0


def cmd_cache(args) -> int:
    if args.cache_command == "list":
        roots = [Path(r) for r in (args.root or [str(Path.cwd()), str(Path.home())])]
        caches = scaffold.find_caches(roots, args.depth)
        if not caches:
            ui.warn("no Lake project with a Mathlib checkout found (try --root DIR or --depth N)")
            return 1
        for cache in caches:
            print(("✔ " if cache.built else "○ ") + cache.describe())
        return 0
    if args.cache_command == "clone":
        src, dst = Path(args.source), Path(args.destination)
        packages = src / ".lake" / "packages"
        if not packages.is_dir():
            ui.error(f"{packages} not found")
            return 2
        start = time.monotonic()
        try:
            method = scaffold.clone_tree(packages, dst / ".lake" / "packages")
        except scaffold.ScaffoldError as exc:
            ui.error(str(exc))
            return 2
        ui.ok(f"cloned {packages} → {dst}/.lake/packages via {method} in {time.monotonic() - start:.1f}s")
        ui.note("keep lake-manifest.json and the Mathlib rev identical to the source, or Lake re-fetches")
        return 0
    return 2


# --------------------------------------------------------------------------- check

def cmd_check(args) -> int:
    root = Path(args.directory).resolve()
    results = checks.static_checks(root, args.config, args.metadata)
    full = args.full or args.build or args.ppall or args.axioms or args.comparator
    low_mem = (not args.parallel) and (args.low_mem or low_memory_machine())
    log = (lambda m: None) if args.json else (lambda m: print(ui.dim(f"    … {m}"), flush=True))
    if full:
        try:
            cfg = checks.load_comparator(root, args.config)
        except (OSError, ValueError) as exc:
            ui.error(f"cannot read {args.config}: {exc}")
            return 2
        theorems = cfg.get("theorem_names", [])
        want = (lambda flag: args.full or flag)
        if not args.json:
            mode = "low-memory serial (LEAN_NUM_THREADS=1)" if low_mem else "serial"
            print(ui.dim(f"  Lean steps run one process at a time — mode: {mode}"))
        built_ok = True
        if want(args.build):
            build = leanrun.serial_build(root, low_mem=low_mem, wfail=True,
                                         allow_mathlib_build=args.allow_mathlib_build, log=log)
            results.append(build)
            built_ok = build.status == "pass"
        if built_ok:
            if want(args.ppall):
                results.append(leanrun.ppall_identity(root, cfg["challenge_module"],
                                                      cfg["solution_module"], theorems, low_mem, log))
            if want(args.axioms):
                results.append(leanrun.axiom_audit(root, cfg["solution_module"], theorems,
                                                   cfg.get("permitted_axioms", STANDARD_AXIOMS),
                                                   low_mem, log))
            if want(args.comparator):
                results.append(leanrun.comparator(root, args.config, no_sandbox=args.no_sandbox, log=log))
        else:
            results.append(ui.Result("Lean checks", "skip", "skipped because the build failed"))
    if not args.json:
        ui.heading(f"palomar-kit check — {root}")
    return ui.print_report(results, as_json=args.json, verbose=args.verbose)


def cmd_ci_check(args) -> int:
    root = Path(args.directory).resolve()
    mode = "full" if args.full else "fast"
    low_mem = (not args.parallel) and (args.low_mem or low_memory_machine())
    log = (lambda m: None) if args.json else (lambda m: print(ui.dim(f"    … {m}"), flush=True))
    if mode == "full" and not args.json:
        label = "low-memory serial (LEAN_NUM_THREADS=1)" if low_mem else "serial"
        print(ui.dim(f"  Lean steps run one process at a time — mode: {label}"))
    report = ci_check.run_ci_check(
        root,
        mode=mode,
        config=args.config,
        metadata=args.metadata,
        no_sandbox=args.no_sandbox,
        low_mem=low_mem,
        allow_mathlib_build=args.allow_mathlib_build,
        log=log,
    )
    ci_check.write_step_summary(report.results, mode=mode)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        return 0 if report.ok else 1
    ui.heading(f"palomar-kit ci-check ({mode}) — {root}")
    rc = ui.print_report(report.results, as_json=False, verbose=args.verbose)
    if args.github_annotations:
        for ann in report.annotations:
            print(ann.to_github_command())
    return rc


# --------------------------------------------------------------------------- submission

def _client(args) -> api.PalomarClient:
    return api.PalomarClient(getattr(args, "submit_url", None), getattr(args, "data_url", None))


def cmd_submit(args) -> int:
    request = api.SubmitRequest(args.repo, args.commit, args.config, args.relationship,
                                args.project_path, args.metadata_path, args.existing_id)
    try:
        request.validate()
    except ValueError as exc:
        ui.error(str(exc))
        return 2
    gh = api.Gh()
    ui.heading("Palomar submission (no-browser gh protocol)")
    print(f"  repository            {request.repository}")
    print(f"  commit                {request.commit}")
    print(f"  comparator config     {request.comparator_config_path}")
    if request.project_path:
        print(f"  project path          {request.project_path}")
    if request.metadata_path:
        print(f"  metadata path         {request.metadata_path}")
    if request.existing_id:
        print(f"  new version of        {request.existing_id}")
    print(f"  relationship          {api.RELATIONSHIP_LABELS[request.relationship]} "
          f"({scaffold.RELATIONSHIPS.get(api.RELATIONSHIP_LABELS[request.relationship], '')})")
    ui.note("  The relationship is a permanent claim about you. This gh path proves write access "
            "and names a GitHub account; it proves less than the browser sign-in.")
    if args.dry_run:
        print()
        print("dry run: would POST /api/submit, tag palomar-verify-<challenge>, create a secret gist,")
        print("POST /api/verify, then delete the tag and the gist, and store the token (0600).")
        return 0
    if not gh.authenticated():
        ui.error("`gh` is not authenticated (run `gh auth login`)")
        return 2
    scopes = gh.scopes()
    if scopes and "gist" not in scopes:
        ui.error("your gh token has no `gist` scope: run `gh auth refresh -s gist`, "
                 "or submit in the browser at https://submit.palomar-registry.org/")
        return 2
    if not gh.commit_exists(request.repository, request.commit):
        ui.error(f"{request.commit} is not on GitHub in {request.repository}: push it first")
        return 2
    if not args.skip_preflight_check:
        conclusion, url = api.preflight_status(gh, request.repository, request.commit)
        if conclusion != "success":
            ui.error(f"Palomar preflight for this commit is {conclusion or 'missing'}"
                     + (f" ({url})" if url else "")
                     + ": Palomar asks you to submit only after `status: pass`")
            ui.note("  (override with --skip-preflight-check if you checked the report yourself)")
            return 2
        ui.ok(f"Palomar preflight passed: {url}")
    if not args.yes and not ui.confirm("Submit this commit to Palomar?"):
        ui.error("not confirmed: nothing was sent")
        return 1
    try:
        record = api.submit(request, _client(args), gh, api.Store(),
                            log=lambda m: print(ui.dim(f"  {m}")))
    except (api.PalomarError, api.GhError, ValueError) as exc:
        ui.error(str(exc))
        if isinstance(exc, api.PalomarError) and exc.retry_after:
            ui.note(f"  retry after {exc.retry_after} s")
        return 1
    ui.ok(f"submitted: {record['submission_id']} (token stored with mode 0600, never printed)")
    print(f"Next:  palomar-kit status {record['submission_id']} --watch   "
          f"then   palomar-kit review {record['submission_id']}")
    return 0


def _submission_id(args) -> Optional[str]:
    """The id given as `SUBMISSION_ID` or `--id` (they must agree); None means the latest."""
    positional, option = getattr(args, "submission_id", None), getattr(args, "id", None)
    if positional and option and positional != option:
        raise ValueError(f"two different submission ids: {positional} and --id {option}")
    return positional or option


def _load(args) -> Optional[dict]:
    try:
        return api.Store().load(_submission_id(args))
    except (FileNotFoundError, ValueError) as exc:
        ui.error(str(exc))
        return None


def _local_submission_state(record: dict) -> str:
    if record.get("registered_at"):
        return "registered"
    if record.get("review_shown"):
        return "review-shown"
    return "saved"


def _cmd_status_all(args) -> int:
    records = api.Store().all()
    client = _client(args) if args.live else None
    entries = []
    had_error = False
    for record in records:
        entry = api.redact(record)
        if client is not None:
            token = record.get("access_token")
            if not token:
                entry["live_error"] = "missing access_token"
                had_error = True
            else:
                try:
                    entry["live"] = client.submission(token)
                except api.PalomarError as exc:
                    entry["live_error"] = str(exc)
                    had_error = True
        entries.append(entry)
    if args.json:
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return 1 if had_error else 0
    if not entries:
        print("no saved submissions")
        return 0
    ui.heading(f"Saved submissions ({len(entries)})")
    for entry in entries:
        sid = entry.get("submission_id", "?")
        repo = entry.get("repository", "?")
        commit = (entry.get("commit") or "")[:12]
        if "live" in entry:
            live = entry["live"]
            status_text = str(live.get("status") or "unknown")
            extra = f"  {live['registered_url']}" if live.get("registered_url") else ""
        elif "live_error" in entry:
            status_text = f"error: {entry['live_error']}"
            extra = ""
        else:
            status_text = _local_submission_state(entry)
            extra = ""
        print(f"  {sid}  {repo}@{commit}  [{status_text}]{extra}")
    return 1 if had_error else 0


def cmd_status(args) -> int:
    if getattr(args, "live", False) and not getattr(args, "all", False):
        ui.error("--live requires --all")
        return 2
    if getattr(args, "all", False):
        if args.submission_id or args.id:
            ui.error("--all cannot be combined with a submission id")
            return 2
        if args.watch:
            ui.error("--all cannot be combined with --watch")
            return 2
        return _cmd_status_all(args)
    record = _load(args)
    if record is None:
        return 2
    client = _client(args)
    while True:
        try:
            payload = client.submission(record["access_token"])
        except api.PalomarError as exc:
            ui.error(str(exc))
            return 1
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            ui.heading(f"{record['submission_id']} — {record['repository']}@{record['commit'][:12]}")
            for line in api.summarize_submission(payload):
                print(f"  {line}")
        status = payload.get("status")
        if not args.watch or status in api.SETTLED:
            if status == "review-ready" and not args.json:  # keep --json output parseable
                print(f"Read the review:  palomar-kit review {record['submission_id']}")
            return 0
        wait = api.poll_interval(status)
        print(ui.dim(f"  next check in {wait} s (human pace, as the protocol asks; Ctrl-C to stop)"))
        try:
            time.sleep(wait)
        except KeyboardInterrupt:
            return 0


def cmd_review(args) -> int:
    record = _load(args)
    if record is None:
        return 2
    try:
        review = _client(args).review(record["access_token"])
    except api.PalomarError as exc:
        ui.error(str(exc))
        return 1
    if review is None:
        ui.warn("no review yet (404 until the review and its digest are recorded); try again later")
        return 1
    digest = api.record_review(api.Store(), record["submission_id"], review)
    print(json.dumps(review, indent=2, ensure_ascii=False))
    print()
    ui.warn("This review is private until registration: do not paste it into a PR or issue.")
    if review.get("blocking_problems_identified"):
        ui.warn("The review identified blocking problems: fix them and submit a new commit.")
    if digest:
        print(f"review_sha256: {digest}")
        print("Only if you decide to publish this entry:  "
              f"palomar-kit register {record['submission_id']} --review-sha256 {digest}")
    return 0


def cmd_register(args) -> int:
    record = _load(args)
    if record is None:
        return 2
    try:
        api.check_register_allowed(record, args.review_sha256)
    except PermissionError as exc:
        ui.error(str(exc))
        return 2
    ui.heading("Register — this is permanent")
    print("  Registration publishes the repository, the commit and the review (with its comments),")
    print("  and creates immutable source-preservation tags.")
    print(f"  submission {record['submission_id']}: {record['repository']}@{record['commit']}")
    if not args.confirm and not ui.confirm("Register this submission?", expected="REGISTER"):
        ui.error("not confirmed: nothing was registered")
        return 1
    try:
        result = _client(args).register(record["access_token"], args.review_sha256)
    except api.PalomarError as exc:
        ui.error(str(exc))
        return 1
    api.Store().update(record["submission_id"], registered_at=api.now())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_withdraw(args) -> int:
    record = _load(args)
    if record is None:
        return 2
    if not args.yes and not ui.confirm(f"Withdraw {record['submission_id']}?"):
        ui.error("not confirmed")
        return 1
    try:
        print(json.dumps(_client(args).withdraw(record["access_token"]), indent=2))
    except api.PalomarError as exc:
        ui.error(str(exc))
        return 1
    return 0


def cmd_submissions(args) -> int:
    records = api.Store().all()
    if not records:
        print("no saved submissions")
        return 0
    for record in records:
        print(json.dumps(api.redact(record), ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- research

def cmd_search(args) -> int:
    try:
        data = _client(args).search(" ".join(args.query))
    except api.PalomarError as exc:
        ui.error(str(exc))
        return 1
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    totals = data.get("totals") or {}
    print(ui.dim(f"registry: {totals.get('results', '?')} results, {totals.get('projects', '?')} projects"))
    entries = data.get("entries", [])[: args.limit]
    for entry in entries:
        repo = (entry.get("source") or {}).get("repository", "")
        print(f"  {entry.get('id')}  {entry.get('title', '')[:90]}")
        print(ui.dim(f"      {repo}  https://palomar-registry.org/entry.html?id={entry.get('id')}"))
    if not entries:
        print("  no matching entries")
    return 0


def cmd_collide(args) -> int:
    gh = None if args.no_gh else api.Gh()
    report = collide_mod.collide(args.terms, _client(args), gh, args.fc_repo,
                                 args.aggregator or collide_mod.DEFAULT_AGGREGATORS,
                                 code_search=not args.no_code_search, refresh=args.refresh)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        return 1 if report.collision_likely else 0
    ui.heading(f"Prior-work check for: {', '.join(args.terms)}")
    for title, hits in (("1. Palomar Registry", report.palomar),
                        ("2. formal-conjectures PRs / issues", report.formal_conjectures),
                        ("3. Aggregators and code search", report.aggregators)):
        print(f"\n{ui.bold(title)}  ({len(hits)})")
        for hit in hits[: args.limit]:
            mark = ui.paint("33", "!") if hit.flagged else " "
            print(f"  {mark} {hit.title[:110]}")
            if hit.url and args.verbose:
                print(ui.dim(f"      {hit.url}"))
        if len(hits) > args.limit:
            print(ui.dim(f"    … {len(hits) - args.limit} more (use --limit)"))
    for message in report.errors:
        ui.warn(message)
    print()
    if report.collision_likely:
        ui.warn("possible collision: read the flagged items before you start")
        return 1
    ui.ok("no prior proof found by these searches (they are not exhaustive)")
    return 0


def _guess_prefix(path: Path) -> str:
    """`Lib/Sub.lean` → `Lib`; a root file `Lib.lean` → `Lib`."""
    parent = path.parent.name
    return parent if parent[:1].isupper() else path.stem


def cmd_typeof(args) -> int:
    try:
        pairs = [typeof_mod.parse_pair(p) for p in args.pair]
    except ValueError as exc:
        ui.error(str(exc))
        return 2
    lib_files = [Path(p) for p in args.lib]
    prefixes = args.local_prefix or sorted({_guess_prefix(Path(p)) for p in args.lib})
    text = typeof_mod.build_transfer(lib_files, args.upstream_import, pairs, prefixes, args.namespace)
    out = Path(args.output)
    out.write_text(text, encoding="utf-8")
    ui.ok(f"wrote {out} ({len(text.splitlines())} lines, {len(pairs)} transfer theorem(s))")
    if args.run:
        if not args.upstream_root:
            ui.error("--run needs --upstream-root (the upstream Lake project, e.g. formal-conjectures)")
            return 2
        result = leanrun.run_transfer(Path(args.upstream_root), out)
        return ui.print_report([result], verbose=True)
    print(f"Run it with:  cd <upstream root> && lake env lean {out.resolve()}")
    return 0


# --------------------------------------------------------------------------- doctor

def cmd_doctor(args) -> int:
    results: List[ui.Result] = []
    total, swap = total_memory_bytes(), swap_used_bytes()
    results.append(ui.Result("machine", "info", f"{platform.system()} {platform.machine()}, "
                             f"RAM {human_bytes(total)}, swap used {human_bytes(swap)}"))
    results.append(ui.Result("build mode", "info",
                             "low-memory serial builds (≤ 16 GiB RAM)" if low_memory_machine()
                             else "serial builds (pass --parallel to let Lake parallelise)"))
    results.append(ui.Result("python", "pass", sys.version.split()[0]))
    for tool in ("lake", "lean", "elan"):
        path = find_tool(tool)
        if path:
            version = run([path, "--version"]).stdout.strip().splitlines()[:1]
            results.append(ui.Result(tool, "pass", (version[0] if version else "") + f"  ({path})"))
        else:
            results.append(ui.Result(tool, "warn", "not found (install elan, or set ELAN_HOME)"))
    results.append(ui.Result("bubblewrap", "pass" if shutil.which("bwrap") else "warn",
                             "present" if shutil.which("bwrap") else
                             "absent: `check --comparator` needs --no-sandbox (Linux CI runs the sandbox)"))
    gh = api.Gh()
    if shutil.which(gh.exe) or Path(gh.exe).exists():
        authed = gh.authenticated()
        scopes = gh.scopes() if authed else []
        results.append(ui.Result("gh", "pass" if authed else "warn",
                                 ("authenticated" if authed else "not authenticated")
                                 + (f", scopes: {', '.join(scopes)}" if scopes else "")))
    else:
        results.append(ui.Result("gh", "warn", "GitHub CLI not installed (needed by submit/collide)"))
    results.append(ui.Result("Palomar minimum toolchain", "info", PALOMAR_MIN_TOOLCHAIN))
    return ui.print_report(results, verbose=True)


# --------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="palomar-kit",
        description="Palomar Registry + formal-conjectures workflow for Lean 4 on small machines.",
        epilog=EPILOG)
    parser.add_argument("--version", action="version", version=f"palomar-kit {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("init", help="scaffold a Palomar-ready project (optionally reusing a Mathlib build)")
    p.add_argument("directory")
    p.add_argument("--name", required=True, help="Lake package and library name, e.g. Erdos611")
    p.add_argument("--namespace", help="namespace of the advertised theorems (default: --name)")
    p.add_argument("--title", help="human title used in docstrings and the README")
    p.add_argument("--toolchain", help=f"Lean toolchain (default {scaffold.DEFAULT_TOOLCHAIN}, "
                                       "or the cache's when --mathlib-from is given)")
    p.add_argument("--mathlib-from", metavar="PROJECT",
                   help="a Lake project with a built Mathlib to clone (APFS clone on macOS)")
    p.add_argument("--relationship", choices=sorted(scaffold.RELATIONSHIPS), default="maintainer",
                   help="relationship declared in the preflight workflow")
    p.add_argument("--pipeline-commit", default=PALOMAR_PIPELINE_COMMIT,
                   help="PalomarSubmission commit pinned in the preflight workflow")
    p.add_argument("--git-author", metavar="'NAME <EMAIL>'", help="local git author for the new repo")
    p.add_argument("--no-git", action="store_true", help="do not run git init")
    p.add_argument("--force", action="store_true", help="write into a non-empty directory")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("cache", help="find or clone built Mathlib caches")
    csub = p.add_subparsers(dest="cache_command", metavar="<list|clone>")
    q = csub.add_parser("list", help="list Lake projects with a Mathlib checkout")
    q.add_argument("--root", action="append", help="directory to search (repeatable)")
    q.add_argument("--depth", type=int, default=4)
    q = csub.add_parser("clone", help="clone SOURCE/.lake/packages into DESTINATION/.lake/packages")
    q.add_argument("source")
    q.add_argument("destination")
    p.set_defaults(func=cmd_cache)

    p = sub.add_parser("check", help="run Palomar's checks locally (static by default, --full for Lean)")
    p.add_argument("directory", nargs="?", default=".")
    p.add_argument("--config", default="comparator.json")
    p.add_argument("--metadata", default="formalization.yaml")
    p.add_argument("--full", action="store_true", help="all Lean steps: build, pp.all, axioms, comparator")
    p.add_argument("--build", action="store_true", help="serial build with --wfail")
    p.add_argument("--ppall", action="store_true", help="pp.all identity of Challenge and Solution")
    p.add_argument("--axioms", action="store_true", help="#print axioms audit")
    p.add_argument("--comparator", action="store_true", help="lake comparator with NanoDa and con-ron")
    p.add_argument("--no-sandbox", action="store_true",
                   help="run lake comparator without bubblewrap (trusted local projects only)")
    p.add_argument("--low-mem", action="store_true", help="force LEAN_NUM_THREADS=1 (default on ≤16 GiB)")
    p.add_argument("--parallel", action="store_true", help="do not force low-memory mode")
    p.add_argument("--allow-mathlib-build", action="store_true",
                   help="allow building Mathlib itself (many processes; not for 8 GB machines)")
    p.add_argument("--json", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("ci-check",
                       help="CI-ready check with proof-hygiene, secret scan and GitHub annotations")
    p.add_argument("directory", nargs="?", default=".")
    mode_group = p.add_mutually_exclusive_group()
    mode_group.add_argument("--fast", action="store_true",
                            help="static + CI hygiene/secret scans only (default, no Lean build)")
    mode_group.add_argument("--full", action="store_true",
                            help="run --fast checks plus serial Lean build, pp.all, axioms and comparator")
    p.add_argument("--config", default="comparator.json")
    p.add_argument("--metadata", default="formalization.yaml")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON report")
    p.add_argument("--github-annotations", action="store_true",
                   help="emit GitHub Actions ::error/::warning workflow annotations")
    p.add_argument("--no-sandbox", action="store_true",
                   help="run lake comparator without bubblewrap in --full mode (trusted projects only)")
    p.add_argument("--low-mem", action="store_true", help="force LEAN_NUM_THREADS=1 (default on ≤16 GiB)")
    p.add_argument("--parallel", action="store_true", help="do not force low-memory mode")
    p.add_argument("--allow-mathlib-build", action="store_true",
                   help="allow building Mathlib itself in --full mode")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_ci_check)

    extract_fc_mod.register_subparser(sub)

    def server_args(q):
        q.add_argument("--submit-url", help=argparse.SUPPRESS)
        q.add_argument("--data-url", help=argparse.SUPPRESS)

    p = sub.add_parser("submit", help="submit a commit with the official 5-step gh protocol")
    p.add_argument("--repo", required=True, help="owner/name on GitHub")
    p.add_argument("--commit", required=True, help="full 40-character SHA (pushed)")
    p.add_argument("--config", default="comparator.json", help="repository-relative comparator config")
    p.add_argument("--relationship", choices=["maintainer", "approved"], required=True,
                   help="maintainer: I am a responsible author or maintainer; "
                        "approved: I have approval from one")
    p.add_argument("--project-path")
    p.add_argument("--metadata-path")
    p.add_argument("--existing-id", help="PALOMAR-… id when submitting a new version")
    p.add_argument("--skip-preflight-check", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="show what would happen and stop")
    p.add_argument("--yes", action="store_true",
                   help="skip the prompt (only after the human agreed to these exact values)")
    server_args(p)
    p.set_defaults(func=cmd_submit)

    def id_args(q):
        # `palomar-kit status bd7au0f7wamg` and `palomar-kit status --id bd7au0f7wamg` are the same.
        q.add_argument("submission_id", nargs="?", metavar="SUBMISSION_ID",
                       help="saved submission id (default: the latest)")
        q.add_argument("--id", metavar="SUBMISSION_ID", help="same as the positional SUBMISSION_ID")

    for name, func, helptext in (("status", cmd_status, "show a saved submission's status"),
                                 ("review", cmd_review, "show the private review and its digest")):
        p = sub.add_parser(name, help=helptext)
        id_args(p)
        if name == "status":
            p.add_argument("--all", action="store_true", help="summarize all saved submissions")
            p.add_argument("--live", action="store_true",
                           help="with --all, query Palomar for each submission's live status")
            p.add_argument("--watch", action="store_true", help="poll at the protocol's human pace")
            p.add_argument("--json", action="store_true")
        server_args(p)
        p.set_defaults(func=func)

    p = sub.add_parser("register", help="register after reading the review (permanent, explicit)")
    id_args(p)
    p.add_argument("--review-sha256", required=True)
    p.add_argument("--confirm", action="store_true",
                   help="skip the REGISTER prompt (only when the human explicitly asked to register)")
    server_args(p)
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("withdraw", help="withdraw a saved submission")
    id_args(p)
    p.add_argument("--yes", action="store_true")
    server_args(p)
    p.set_defaults(func=cmd_withdraw)

    p = sub.add_parser("submissions", help="list saved submissions (tokens redacted)")
    p.set_defaults(func=cmd_submissions)

    p = sub.add_parser("search", help="search the Palomar Registry (read-only)")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    server_args(p)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("collide", help="prior-work check: Palomar, formal-conjectures, aggregators")
    p.add_argument("terms", nargs="+", help="e.g. erdos_611 'Erdős 611' bollobas_erdos")
    p.add_argument("--fc-repo", default=collide_mod.DEFAULT_FC)
    p.add_argument("--aggregator", action="append", help="owner/name of an aggregator repo (repeatable)")
    p.add_argument("--no-code-search", action="store_true")
    p.add_argument("--no-gh", action="store_true", help="only query the Palomar Registry")
    p.add_argument("--refresh", action="store_true", help="refetch cached aggregator trees")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--json", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    server_args(p)
    p.set_defaults(func=cmd_collide)

    p = sub.add_parser("typeof", help="generate (and run) a type_of%% transfer check against upstream")
    p.add_argument("--lib", action="append", required=True, help="library .lean file, in order (repeatable)")
    p.add_argument("--upstream-import", action="append", required=True,
                   help="upstream module to import, e.g. 'FormalConjectures.ErdosProblems.«611»'")
    p.add_argument("--pair", action="append", required=True, metavar="UPSTREAM=LOCAL",
                   help="upstream declaration = local theorem proving it (repeatable)")
    p.add_argument("--local-prefix", action="append",
                   help="module prefix of the library (imports under it are dropped)")
    p.add_argument("--namespace", default="PalomarTransfer")
    p.add_argument("-o", "--output", default="TypeOfTransfer.lean")
    p.add_argument("--run", action="store_true", help="compile it with `lake env lean` in --upstream-root")
    p.add_argument("--upstream-root", help="upstream Lake project root (e.g. formal-conjectures)")
    p.set_defaults(func=cmd_typeof)

    p = sub.add_parser("doctor", help="report tools, memory and authentication")
    p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    if args.command == "cache" and not args.cache_command:
        parser.parse_args(["cache", "--help"])
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
