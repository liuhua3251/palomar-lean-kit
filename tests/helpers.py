"""Test doubles: a fake Palomar server, and fake `gh` / `lake` / `lean` executables."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class FakePalomar:
    """An HTTP server speaking the submission and data APIs, recording every request."""

    def __init__(self):
        self.requests = []
        self.verify_status = 200
        self.review_ready = True
        self.status_sequence = ["verifying", "awaiting-review", "review-ready"]
        self.registered = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, payload):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _record(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                outer.requests.append({"method": self.command, "path": self.path,
                                       "auth": self.headers.get("Authorization"), "body": body})
                return body

            def do_GET(self):
                self._record()
                if self.path.startswith("/api/v1/results"):
                    return self._send(200, {"totals": {"results": 2, "projects": 2}, "entries": [
                        {"id": "PALOMAR-2026-11-29-000065", "title": "Sidorenko cases",
                         "source": {"repository": "someone/sidorenko"}},
                        {"id": "PALOMAR-2026-11-28-000001", "title": "Lindström bound",
                         "formalization": {"theorem_names": ["Erdos30.erdos_30.variants.lindstrom"]},
                         "source": {"repository": "someone/sidon"}}]})
                if self.headers.get("Authorization") != "Bearer tok-SECRET-123":
                    return self._send(401, {"error": "bad token"})
                if self.path == "/api/submission":
                    status = outer.status_sequence.pop(0) if len(outer.status_sequence) > 1 \
                        else outer.status_sequence[0]
                    return self._send(200, {"status": status, "run": {"url": "https://ci/run/1"},
                                            "events": [{"at": "t1", "status": status}]})
                if self.path == "/api/review":
                    if not outer.review_ready:
                        return self._send(404, {"error": "not yet"})
                    return self._send(200, {"blocking_problems_identified": False,
                                            "requested_changes": [], "review_sha256": "ab" * 32})
                return self._send(404, {"error": "unknown"})

            def do_POST(self):
                body = self._record()
                if self.path == "/api/submit":
                    return self._send(200, {"pending_secret": "pend-XYZ", "challenge": "chal1234abcd",
                                            "instructions": "tag and gist"})
                if self.path == "/api/verify":
                    if outer.verify_status != 200:
                        return self._send(outer.verify_status, {"error": "proof did not hold"})
                    return self._send(200, {"submission_id": "sub-0001", "access_token": "tok-SECRET-123"})
                if self.headers.get("Authorization") != "Bearer tok-SECRET-123":
                    return self._send(401, {"error": "bad token"})
                if self.path == "/register":
                    outer.registered.append(body)
                    return self._send(200, {"registered_url": "https://palomar-registry.org/entry?id=X"})
                if self.path == "/withdraw":
                    return self._send(200, {"status": "withdrawn"})
                return self._send(404, {"error": "unknown"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def paths(self):
        return [(r["method"], r["path"]) for r in self.requests]


FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
stdin = sys.stdin.read() if "--input" in args else ""
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "stdin": stdin}) + "\n")
fail = os.environ.get("FAKE_GH_FAIL", "")
if fail and fail in " ".join(args):
    sys.stderr.write("simulated failure\n"); sys.exit(1)
if args[:2] == ["auth", "status"]:
    sys.exit(0)
if args[:3] == ["api", "-i", "user"]:
    print("HTTP/2.0 200 OK\nX-Oauth-Scopes: gist, repo\n\n{}"); sys.exit(0)
if args[:1] == ["api"] and "/commits/" in args[1]:
    print(args[1].rsplit("/", 1)[1]); sys.exit(0)
if args[:2] == ["run", "list"]:
    print(json.dumps([{"workflowName": "CI", "conclusion": "success", "url": "u1"},
                      {"workflowName": "Palomar preflight", "conclusion": os.environ.get("FAKE_PREFLIGHT", "success"),
                       "url": "https://github.com/o/r/actions/runs/7"}])); sys.exit(0)
if args[:3] == ["api", "-X", "POST"] and args[3] == "gists":
    payload = json.loads(stdin)
    print(json.dumps({"id": "gist-42", "public": payload["public"]})); sys.exit(0)
if args[:3] == ["api", "-X", "POST"]:
    print("{}"); sys.exit(0)
if args[:3] == ["api", "-X", "DELETE"]:
    sys.exit(0)
if args[:2] == ["search", "prs"]:
    print(json.dumps([{"number": 8277, "title": "add formal_proof links for Sidon asymptotics",
                       "state": "open", "url": "https://github.com/x/pull/8277"}])); sys.exit(0)
if args[:2] == ["search", "issues"]:
    print(json.dumps([{"number": 205, "title": "Erdos Problem 30", "state": "closed",
                       "url": "https://github.com/x/issues/205"}])); sys.exit(0)
if args[:2] == ["search", "code"]:
    print(json.dumps([{"repository": {"nameWithOwner": "someone/proofs"}, "path": "Erdos30.lean",
                       "url": "https://github.com/someone/proofs/blob/main/Erdos30.lean"},
                      {"repository": {"nameWithOwner": "google-deepmind/formal-conjectures"},
                       "path": "FormalConjectures/ErdosProblems/30.lean", "url": "u"}])); sys.exit(0)
if args[:1] == ["api"] and "/git/trees/" in args[1]:
    print(json.dumps(["proofs/Erdos30.erdos_30.variants.lindstrom.lean", "README.md"])); sys.exit(0)
print("{}")
'''

FAKE_LAKE = r'''#!/usr/bin/env python3
import json, os, re, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LAKE_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "env_threads": os.environ.get("LEAN_NUM_THREADS")}) + "\n")
if args and args[0] in ("build", "--wfail"):
    if os.environ.get("FAKE_LAKE_FAIL") and os.environ["FAKE_LAKE_FAIL"] in args:
        print("error: simulated build failure"); sys.exit(1)
    print("Build completed successfully"); sys.exit(0)
if args[:2] == ["env", "lean"]:
    src = open(args[-1]).read()
    if "getModuleIdx?" in src:
        print("PALOMARKIT\tdef\tFoo.size")
        print("PALOMARKIT\ttheorem\tFoo.main_result")
        print("PALOMARKIT\ttheorem\tFoo.helper")
        print("PALOMARKIT\tdef\tFoo.main_result.proof_1")
        sys.exit(0)
    if "#print axioms" in src:
        for name in re.findall(r"#print axioms (\S+)", src):
            axioms = os.environ.get("FAKE_AXIOMS", "propext, Classical.choice, Quot.sound")
            print(f"'{name}' depends on axioms: [{axioms}]")
        sys.exit(0)
    if "PALOMARKIT-BEGIN" in src:
        module = re.search(r"^import (\S+)", src, re.M).group(1)
        for name in re.findall(r'PALOMARKIT-BEGIN ([^"]+)"', src):
            print(f"PALOMARKIT-BEGIN {name}")
            body = f"def {name} : Nat := 1"
            if module == "Solution" and name == os.environ.get("FAKE_DIFF", ""):
                body += " -- different"
            print(body)
        print("PALOMARKIT-END")
        sys.exit(0)
    print("transfer"); sys.exit(0)
if args and args[0] == "comparator":
    print("Running Lean default kernel on solution")
    print("Lean default kernel accepts the solution")
    print("Your solution is okay!")
    sys.exit(0)
sys.exit(0)
'''

FAKE_LEAN = r'''#!/usr/bin/env python3
import os, sys
if "--print-prefix" in sys.argv:
    print(os.environ.get("FAKE_PREFIX", "/nonexistent")); sys.exit(0)
print("Lean (version 4.36.0, fake)")
'''


class ToolTestCase(unittest.TestCase):
    """Creates a temp dir with fake gh/lake/lean on PATH and an isolated palomar-kit home."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="palomar-kit-test-")
        self.tmp = Path(self._tmp.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, text in (("gh", FAKE_GH), ("lake", FAKE_LAKE), ("lean", FAKE_LEAN)):
            path = self.bin / name
            path.write_text(text)
            path.chmod(0o755)
        self.gh_log = self.tmp / "gh.log"
        self.lake_log = self.tmp / "lake.log"
        self._env = dict(os.environ)
        os.environ.update({
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "PALOMAR_KIT_GH": str(self.bin / "gh"),
            "PALOMAR_KIT_HOME": str(self.tmp / "home"),
            "PALOMAR_KIT_CACHE": str(self.tmp / "cache"),
            "FAKE_GH_LOG": str(self.gh_log),
            "FAKE_LAKE_LOG": str(self.lake_log),
            "NO_COLOR": "1",
            "ELAN_HOME": str(self.tmp / "no-elan"),
        })

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def gh_calls(self):
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()]

    def lake_calls(self):
        if not self.lake_log.exists():
            return []
        return [json.loads(line) for line in self.lake_log.read_text().splitlines()]
