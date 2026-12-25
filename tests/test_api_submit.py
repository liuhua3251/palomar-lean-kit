import http.client
import io
import json
import os
import ssl
import stat
import unittest
import urllib.error
from contextlib import redirect_stdout
from email.message import Message
from pathlib import Path
from unittest import mock

from helpers import FakePalomar, ToolTestCase

from palomar_kit import api, cli

SHA = "7e88f640ee090373429047542f28222eb34052d9"


class SubmitFlowTests(ToolTestCase):
    def request(self, **kw):
        return api.SubmitRequest("owner/repo", SHA, "comparator.json", kw.get("relationship", "maintainer"))

    def test_five_step_protocol_and_private_token(self):
        with FakePalomar() as server:
            client = api.PalomarClient(server.url, server.url)
            out = io.StringIO()
            with redirect_stdout(out):
                record = api.submit(self.request(), client, api.Gh(), api.Store())
            self.assertEqual(server.paths(), [("POST", "/api/submit"), ("POST", "/api/verify")])
            intake = server.requests[0]["body"]
            self.assertEqual(intake, {"repository": "owner/repo", "commit": SHA,
                                      "comparator_config_path": "comparator.json",
                                      "authorization_relationship": "maintainer"})
            self.assertEqual(server.requests[1]["body"], {"pending_secret": "pend-XYZ", "gist_id": "gist-42"})
        calls = [c["args"] for c in self.gh_calls()]
        self.assertEqual(calls[0], ["api", "-X", "POST", "repos/owner/repo/git/refs",
                                    "-f", "ref=refs/tags/palomar-verify-chal1234abcd", "-f", f"sha={SHA}"])
        gist = self.gh_calls()[1]
        self.assertEqual(json.loads(gist["stdin"]),
                         {"public": False, "files": {"palomar.txt": {"content": "chal1234abcd"}}})
        self.assertIn(["api", "-X", "DELETE", "repos/owner/repo/git/refs/tags/palomar-verify-chal1234abcd"], calls)
        self.assertIn(["api", "-X", "DELETE", "gists/gist-42"], calls)
        path = api.Store().path("sub-0001")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(record["access_token"], "tok-SECRET-123")
        self.assertNotIn("tok-SECRET-123", out.getvalue())
        self.assertNotIn("pend-XYZ", out.getvalue())

    def test_cleanup_runs_when_verification_fails(self):
        with FakePalomar() as server:
            server.verify_status = 403
            with self.assertRaises(api.PalomarError):
                with redirect_stdout(io.StringIO()):
                    api.submit(self.request(), api.PalomarClient(server.url, server.url), api.Gh(), api.Store())
        calls = [c["args"] for c in self.gh_calls()]
        self.assertIn(["api", "-X", "DELETE", "gists/gist-42"], calls)
        self.assertTrue(any(c[:3] == ["api", "-X", "DELETE"] and "refs/tags" in c[3] for c in calls))
        self.assertFalse(api.Store().root.exists() and list(api.Store().root.glob("sub-*.json")))

    def test_validation(self):
        for bad in (api.SubmitRequest("not a repo", SHA), api.SubmitRequest("o/r", "abc"),
                    api.SubmitRequest("o/r", SHA, relationship="technical-test"),
                    api.SubmitRequest("o/r", SHA, comparator_config_path="../x.json")):
            with self.assertRaises(ValueError):
                bad.validate()

    def test_cli_submit_requires_preflight_and_confirmation(self):
        with FakePalomar() as server:
            base = ["submit", "--repo", "owner/repo", "--commit", SHA, "--relationship", "maintainer",
                    "--submit-url", server.url, "--data-url", server.url]
            os.environ["FAKE_PREFLIGHT"] = "failure"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(base + ["--yes"]), 2)
            os.environ["FAKE_PREFLIGHT"] = "success"
            with redirect_stdout(io.StringIO()), mock.patch("sys.stdin", io.StringIO("")):
                self.assertEqual(cli.main(base), 1)  # stdin is not a TTY: no confirmation
            self.assertEqual(server.requests, [])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(base + ["--yes"]), 0)
            self.assertEqual(server.paths()[0], ("POST", "/api/submit"))

    def test_dry_run_sends_nothing(self):
        with FakePalomar() as server:
            with redirect_stdout(io.StringIO()):
                code = cli.main(["submit", "--repo", "owner/repo", "--commit", SHA, "--relationship",
                                 "approved", "--dry-run", "--submit-url", server.url])
            self.assertEqual((code, server.requests), (0, []))
        self.assertEqual(self.gh_calls(), [])


class AfterSubmitTests(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.server = FakePalomar().__enter__()
        self.addCleanup(self.server.__exit__)
        api.Store().save({"submission_id": "sub-0001", "access_token": "tok-SECRET-123",
                          "repository": "owner/repo", "commit": SHA})
        self.urls = ["--submit-url", self.server.url, "--data-url", self.server.url]

    def run_cli(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(argv + self.urls)
        return code, out.getvalue()

    def test_status_and_review_never_register(self):
        code, out = self.run_cli(["status"])
        self.assertEqual(code, 0)
        self.assertIn("status: verifying", out)
        self.assertNotIn("tok-SECRET-123", out)
        code, out = self.run_cli(["review"])
        self.assertEqual(code, 0)
        self.assertIn("review_sha256: " + "ab" * 32, out)
        self.assertNotIn(("POST", "/register"), self.server.paths())
        self.assertEqual(self.server.requests[0]["auth"], "Bearer tok-SECRET-123")

    def test_review_not_ready(self):
        self.server.review_ready = False
        code, _ = self.run_cli(["review"])
        self.assertEqual(code, 1)

    def test_register_needs_shown_review_and_confirmation(self):
        digest = "ab" * 32
        self.assertEqual(self.run_cli(["register", "--review-sha256", digest, "--confirm"])[0], 2)
        self.run_cli(["review"])
        self.assertEqual(self.run_cli(["register", "--review-sha256", "cd" * 32, "--confirm"])[0], 2)
        with mock.patch("sys.stdin", io.StringIO("")):
            self.assertEqual(self.run_cli(["register", "--review-sha256", digest])[0], 1)  # no TTY
        self.assertEqual(self.server.registered, [])
        self.assertEqual(self.run_cli(["register", "--review-sha256", digest, "--confirm"])[0], 0)
        self.assertEqual(self.server.registered, [{"review_sha256": digest}])

    def test_submission_id_parses_as_positional_or_option(self):
        parser = cli.build_parser()
        for command in ("status", "review", "withdraw"):
            args = parser.parse_args([command, "bd7au0f7wamg"])
            self.assertEqual((args.submission_id, args.id), ("bd7au0f7wamg", None))
            args = parser.parse_args([command, "--id", "bd7au0f7wamg"])
            self.assertEqual((args.submission_id, args.id), (None, "bd7au0f7wamg"))
            args = parser.parse_args([command])
            self.assertEqual((args.submission_id, args.id), (None, None))
        args = parser.parse_args(["register", "bd7au0f7wamg", "--review-sha256", "ab" * 32])
        self.assertEqual((args.submission_id, args.review_sha256), ("bd7au0f7wamg", "ab" * 32))
        args = parser.parse_args(["status", "--watch", "bd7au0f7wamg", "--json"])
        self.assertEqual((args.submission_id, args.watch, args.json), ("bd7au0f7wamg", True, True))

    def test_positional_submission_id_selects_that_submission(self):
        # sub-0002 is saved last, so it is the default; the positional id picks sub-0001.
        api.Store().save({"submission_id": "sub-0002", "access_token": "tok-SECRET-123",
                          "repository": "owner/other", "commit": "0" * 40})
        code, out = self.run_cli(["status"])
        self.assertEqual(code, 0)
        self.assertIn("sub-0002 — owner/other@", out)
        code, out = self.run_cli(["status", "sub-0001"])
        self.assertEqual(code, 0)
        self.assertIn("sub-0001 — owner/repo@", out)
        code, out = self.run_cli(["status", "--json", "sub-0001"])
        self.assertEqual((code, json.loads(out)["status"]), (0, "review-ready"))  # pure JSON
        code, out = self.run_cli(["review", "sub-0001"])
        self.assertEqual(code, 0)
        self.assertIn("palomar-kit register sub-0001 --review-sha256 " + "ab" * 32, out)
        self.assertIn("sha256", api.Store().load("sub-0001")["review_shown"])
        self.assertNotIn("review_shown", api.Store().load("sub-0002"))
        self.assertEqual(self.run_cli(["register", "sub-0001", "--review-sha256", "ab" * 32,
                                       "--confirm"])[0], 0)
        self.assertEqual(self.server.registered, [{"review_sha256": "ab" * 32}])
        self.assertIn("registered_at", api.Store().load("sub-0001"))
        self.assertEqual(self.run_cli(["withdraw", "sub-0001", "--yes"])[0], 0)
        self.assertEqual(self.server.paths()[-1], ("POST", "/withdraw"))

    def test_positional_and_option_ids_must_agree(self):
        self.assertEqual(self.run_cli(["status", "sub-0001", "--id", "sub-0001"])[0], 0)
        for argv in (["status", "sub-0001", "--id", "sub-9999"],
                     ["withdraw", "sub-0001", "--id", "sub-9999", "--yes"],
                     ["register", "sub-0001", "--id", "sub-9999", "--review-sha256", "ab" * 32,
                      "--confirm"]):
            self.assertEqual(self.run_cli(argv)[0], 2, argv)
        self.assertEqual(self.run_cli(["review", "sub-9999"])[0], 2)    # no such saved submission
        self.assertEqual(self.run_cli(["status", "../../etc"])[0], 2)   # not a valid id
        self.assertNotIn(("POST", "/withdraw"), self.server.paths())
        self.assertEqual(self.server.registered, [])

    def test_poll_intervals_and_submissions_listing(self):
        self.assertEqual(api.poll_interval("verifying"), 60)
        self.assertEqual(api.poll_interval("awaiting-review"), 300)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["submissions"])
        out = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn('"access_token": "***"', out)

    def test_search(self):
        code, out = self.run_cli(["search", "sidorenko"])
        self.assertEqual(code, 0)
        self.assertIn("PALOMAR-2026-11-29-000065", out)
        self.assertEqual(self.server.requests[-1]["path"], "/api/v1/results?q=sidorenko")

    def test_status_all_offline(self):
        api.Store().save({"submission_id": "sub-0002", "access_token": "tok-OTHER-999",
                          "repository": "owner/other", "commit": "1" * 40,
                          "registered_at": "2026-12-08T00:00:00Z"})
        code, out = self.run_cli(["status", "--all"])
        self.assertEqual(code, 0)
        self.assertEqual(self.server.requests, [])
        self.assertIn("sub-0001", out)
        self.assertIn("[saved]", out)
        self.assertIn("sub-0002", out)
        self.assertIn("[registered]", out)
        self.assertNotIn("tok-SECRET-123", out)
        self.assertNotIn("tok-OTHER-999", out)

    def test_status_all_json_and_empty_store(self):
        code, out = self.run_cli(["status", "--all", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(self.server.requests, [])
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["submission_id"], "sub-0001")
        self.assertEqual(rows[0]["access_token"], "***")
        # Clear local store to verify empty handling
        for p in api.Store().root.glob("*.json"):
            p.unlink()
        code, out = self.run_cli(["status", "--all", "--json"])
        self.assertEqual((code, json.loads(out)), (0, []))
        code, out = self.run_cli(["status", "--all"])
        self.assertEqual(code, 0)
        self.assertIn("no saved submissions", out)

    def test_status_all_live_and_partial_error(self):
        api.Store().save({"submission_id": "sub-0002", "access_token": "tok-BAD",
                          "repository": "owner/bad", "commit": "2" * 40})
        code, out = self.run_cli(["status", "--all", "--live"])
        self.assertEqual(code, 1)
        self.assertEqual(self.server.paths(), [("GET", "/api/submission"), ("GET", "/api/submission")])
        self.assertIn("sub-0001", out)
        self.assertIn("[verifying]", out)
        self.assertIn("sub-0002", out)
        self.assertIn("[error:", out)
        self.assertNotIn("tok-SECRET-123", out)
        self.assertNotIn("tok-BAD", out)

    def test_status_all_live_json_success(self):
        code, out = self.run_cli(["status", "--all", "--live", "--json"])
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["access_token"], "***")
        self.assertEqual(rows[0]["live"]["status"], "verifying")

    def test_status_all_invalid_flag_combinations(self):
        for argv in (["status", "--all", "sub-0001"],
                     ["status", "--all", "--id", "sub-0001"],
                     ["status", "--all", "--watch"],
                     ["status", "--live"]):
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(argv + self.urls)
            self.assertEqual(code, 2, argv)
        self.assertEqual(self.server.requests, [])


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._body = json.dumps(payload).encode()
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int, payload: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://submit.palomar-registry.org/api/submission",
        code,
        f"Err {code}",
        Message(),
        io.BytesIO(json.dumps(payload).encode()),
    )


class ClientRetryTests(unittest.TestCase):
    def _client(self, retries=3):
        sleeps = []
        client = api.PalomarClient("https://submit.example", "https://data.example",
                                   retries=retries, backoff=1.0, sleep=sleeps.append)
        return client, sleeps

    def test_get_retries_urlerror_and_succeeds(self):
        client, sleeps = self._client()
        side_effects = [urllib.error.URLError("eof"), urllib.error.URLError("reset"),
                        _FakeResponse({"status": "verifying"})]
        with mock.patch("urllib.request.urlopen", side_effect=side_effects) as m:
            res = client.submission("tok")
        self.assertEqual(res["status"], "verifying")
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_get_retries_sslerror(self):
        client, sleeps = self._client()
        with mock.patch("urllib.request.urlopen",
                        side_effect=[ssl.SSLError("EOF occurred"), _FakeResponse({"entries": []})]) as m:
            res = client.search("erdos")
        self.assertEqual(res, {"entries": []})
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [1.0])

    def test_get_retries_http_exception(self):
        client, sleeps = self._client()
        with mock.patch("urllib.request.urlopen",
                        side_effect=[http.client.RemoteDisconnected("closed"),
                                     _FakeResponse({"status": "ok"})]) as m:
            res = client.submission("tok")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [1.0])

    def test_get_retries_timeout(self):
        client, sleeps = self._client()
        with mock.patch("urllib.request.urlopen",
                        side_effect=[TimeoutError("timed out"), _FakeResponse({"status": "ok"})]) as m:
            res = client.submission("tok")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [1.0])

    def test_get_retries_503_then_succeeds(self):
        client, sleeps = self._client()
        with mock.patch("urllib.request.urlopen",
                        side_effect=[_http_error(503, {"error": "busy"}),
                                     _FakeResponse({"status": "review-ready"})]) as m:
            res = client.submission("tok")
        self.assertEqual(res["status"], "review-ready")
        self.assertEqual(m.call_count, 2)
        self.assertEqual(sleeps, [1.0])

    def test_get_exhausts_retries(self):
        client, sleeps = self._client(retries=2)
        errs = [urllib.error.URLError("down")] * 3
        with mock.patch("urllib.request.urlopen", side_effect=errs) as m:
            with self.assertRaises(api.PalomarError):
                client.submission("tok")
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_get_never_retries_4xx(self):
        client, sleeps = self._client()
        for code in (401, 404):
            with mock.patch("urllib.request.urlopen", side_effect=_http_error(code, {"error": "nope"})) as m:
                with self.assertRaises(api.PalomarError) as ctx:
                    client._request("GET", "https://submit.example/api/review")
            self.assertEqual(ctx.exception.status, code)
            self.assertEqual(m.call_count, 1)
        self.assertEqual(sleeps, [])

    def test_post_never_retries_urlerror_or_500(self):
        client, sleeps = self._client()
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("eof")) as m:
            with self.assertRaises(api.PalomarError):
                client.register("tok", "ab" * 32)
        self.assertEqual(m.call_count, 1)
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(500, {"error": "boom"})) as m:
            with self.assertRaises(api.PalomarError) as ctx:
                client.withdraw("tok")
        self.assertEqual(ctx.exception.status, 500)
        self.assertEqual(m.call_count, 1)
        self.assertEqual(sleeps, [])


if __name__ == "__main__":
    unittest.main()
