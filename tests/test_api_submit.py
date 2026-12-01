import io
import json
import os
import stat
import unittest
from contextlib import redirect_stdout
from pathlib import Path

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
            with redirect_stdout(io.StringIO()):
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


if __name__ == "__main__":
    unittest.main()
