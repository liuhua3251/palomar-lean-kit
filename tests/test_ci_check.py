import io
import json
import os
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import FIXTURES, ToolTestCase

from palomar_kit import ci_check, cli, leanrun, scaffold, ui, yamlmini

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_clean_project(tmp: Path, name: str = "Demo") -> Path:
    """Create a scaffolded project that passes every static and CI fast check."""
    root = scaffold.init_project(tmp / "proj", name, git_init=False).root
    shutil.copy(FIXTURES / "formalization-611.yaml", root / "formalization.yaml")
    # Align comparator theorem name with the fixture's alignment section so there are no warnings.
    meta = (root / "formalization.yaml").read_text(encoding="utf-8")
    meta = meta.replace(
        "Erdos611.erdos_611.variants.bollobas_erdos",
        f"{name}.main_result",
    )
    (root / "formalization.yaml").write_text(meta, encoding="utf-8")
    (root / "lake-manifest.json").write_text(
        json.dumps({"version": "1.3.0", "packagesDir": ".lake/packages", "name": name, "packages": []}),
        encoding="utf-8",
    )
    return root


class CiCheckTests(ToolTestCase):
    def test_clean_project_passes_fast_mode(self):
        root = _make_clean_project(self.tmp)
        report = ci_check.run_ci_check(root, mode="fast")
        self.assertTrue(report.ok, [r.to_dict() for r in report.results if r.failed])
        self.assertEqual(report.mode, "fast")
        names = {r.name for r in report.results}
        self.assertIn("Lean sources", names)
        self.assertIn("comparator.json", names)
        self.assertIn("Lean proof hygiene", names)
        self.assertIn("Secrets & privacy", names)
        self.assertEqual([a for a in report.annotations if a.level == "error"], [])

    def test_detects_sorry_outside_challenge_only(self):
        root = _make_clean_project(self.tmp)
        # Challenge.lean already contains `sorry` — must not fail hygiene.
        self.assertIn("sorry", (root / "Challenge.lean").read_text(encoding="utf-8"))
        # Add `sorry` to Solution.lean.
        sol = root / "Solution.lean"
        sol.write_text(
            "module\n\nnamespace Demo\ntheorem main_result (n : Nat) : n + n = 2 * n := by\n  sorry\nend Demo\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_lean_proof_hygiene(root)
        self.assertEqual(res.status, "fail")
        self.assertEqual(len(anns), 1)
        self.assertEqual(anns[0].file, "Solution.lean")
        self.assertEqual(anns[0].line, 5)
        self.assertIn("sorry", anns[0].message)

    def test_detects_admit_and_native_decide(self):
        root = _make_clean_project(self.tmp)
        basic = root / "Demo" / "Basic.lean"
        basic.write_text(
            "module\n\ntheorem t1 : True := by\n  admit\n\ntheorem t2 : 1 + 1 = 2 := by\n  native_decide\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_lean_proof_hygiene(root)
        self.assertEqual(res.status, "fail")
        hits = [(a.file, a.line, a.message) for a in anns]
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0][0], "Demo/Basic.lean")
        self.assertEqual(hits[0][1], 4)
        self.assertIn("admit", hits[0][2])
        self.assertEqual(hits[1][1], 7)
        self.assertIn("native_decide", hits[1][2])

    def test_detects_standalone_axiom_declaration(self):
        root = _make_clean_project(self.tmp)
        extra = root / "Demo" / "Extra.lean"
        extra.write_text(
            "module\n\n"
            "def axiom_helper : Nat := 1\n"
            "#print axioms axiom_helper\n"
            "axiom bad_ax : False\n"
            "private axiom sneaky_ax : True\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_lean_proof_hygiene(root)
        self.assertEqual(res.status, "fail")
        self.assertEqual([(a.file, a.line) for a in anns], [("Demo/Extra.lean", 5), ("Demo/Extra.lean", 6)])
        for a in anns:
            self.assertIn("axiom", a.message)

    def test_comments_and_strings_do_not_false_positive(self):
        root = _make_clean_project(self.tmp)
        basic = root / "Demo" / "Basic.lean"
        basic.write_text(
            "module\n"
            "-- sorry admit native_decide\n"
            "-- axiom fake_line : False\n"
            "/- block comment with sorry\n"
            "   /- nested comment with native_decide and\n"
            "axiom nested_fake : False\n"
            "   -/\n"
            "   still in comment: admit\n"
            "-/\n"
            "/-- Doc comment mentioning `sorry` and `native_decide`. -/\n"
            'def msg1 : String := "sorry admit native_decide \\"quoted\\" "\n'
            'def msg2 : String := r#"raw sorry and axiom raw_fake : False"#\n'
            "def my_sorry_var : Nat := 0\n"
            "theorem real_ok : True := trivial\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_lean_proof_hygiene(root)
        self.assertEqual(res.status, "pass", res.details)
        self.assertEqual(anns, [])

    def test_line_numbers_preserved_after_multiline_comments(self):
        root = _make_clean_project(self.tmp)
        basic = root / "Demo" / "Basic.lean"
        basic.write_text(
            "module\n"
            "/-\n"
            "line 3 comment\n"
            "line 4 comment\n"
            "-/\n"
            "theorem t : True := by\n"
            "  sorry\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_lean_proof_hygiene(root)
        self.assertEqual(res.status, "fail")
        self.assertEqual(len(anns), 1)
        self.assertEqual(anns[0].line, 7)

    def test_invalid_comparator_axioms_detected(self):
        root = _make_clean_project(self.tmp)
        cfg = json.loads((root / "comparator.json").read_text(encoding="utf-8"))
        cfg["permitted_axioms"] = ["propext", "sorryAx"]
        (root / "comparator.json").write_text(json.dumps(cfg), encoding="utf-8")
        report = ci_check.run_ci_check(root, mode="fast")
        self.assertFalse(report.ok)
        comp = {r.name: r for r in report.results}["comparator.json"]
        self.assertEqual(comp.status, "fail")
        self.assertTrue(any(a.file == "comparator.json" and a.level == "error" for a in report.annotations))

    def test_detects_hardcoded_token_pattern(self):
        root = _make_clean_project(self.tmp)
        # Construct synthetic non-real token strings dynamically.
        fake_gh = "ghp_" + ("A" * 36)
        fake_aws = "AKIA" + ("0" * 16)
        (root / "notes.txt").write_text(f"token = {fake_gh}\naws = {fake_aws}\n", encoding="utf-8")
        res, anns = ci_check.scan_secrets_and_emails(root)
        self.assertEqual(res.status, "fail")
        self.assertEqual(len(anns), 2)
        self.assertEqual([a.line for a in anns], [1, 2])
        self.assertTrue(all(a.level == "error" for a in anns))
        # Ensure raw token values are not echoed in annotations.
        for a in anns:
            self.assertNotIn(fake_gh, a.message)
            self.assertNotIn(fake_aws, a.message)

    def test_detects_private_email_warning_and_ignores_safe_domains(self):
        root = _make_clean_project(self.tmp)
        (root / "notes.txt").write_text(
            "safe1: user@example.com\n"
            "safe2: 12345+bot@users.noreply.github.com\n"
            "warn1: researcher@private-dept.invalid-tld.org\n",
            encoding="utf-8",
        )
        res, anns = ci_check.scan_secrets_and_emails(root)
        self.assertEqual(res.status, "warn")
        self.assertEqual(len(anns), 1)
        self.assertEqual(anns[0].level, "warning")
        self.assertEqual(anns[0].file, "notes.txt")
        self.assertEqual(anns[0].line, 3)

    def test_json_output_format_pass_and_fail(self):
        root = _make_clean_project(self.tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["ci-check", str(root), "--fast", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "fast")
        self.assertIsInstance(payload["results"], list)
        self.assertIsInstance(payload["annotations"], list)

        # Introduce a sorry and verify exit code 1 + JSON structure.
        (root / "Solution.lean").write_text("module\ntheorem x : True := by sorry\n", encoding="utf-8")
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["ci-check", str(root), "--fast", "--json"])
        self.assertEqual(rc2, 1)
        payload2 = json.loads(buf2.getvalue())
        self.assertFalse(payload2["ok"])
        self.assertTrue(any(a.get("file") == "Solution.lean" for a in payload2["annotations"]))

    def test_github_annotations_output_format(self):
        root = _make_clean_project(self.tmp)
        (root / "Solution.lean").write_text("module\ntheorem x : True := by\n  sorry\n", encoding="utf-8")
        (root / "contact.txt").write_text("mail: person@private-lab.org\n", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["ci-check", str(root), "--fast", "--github-annotations"])
        self.assertEqual(rc, 1)
        out = buf.getvalue()
        self.assertIn("::error file=Solution.lean,line=3::", out)
        self.assertIn("::warning file=contact.txt,line=1::", out)

    def test_github_step_summary_written(self):
        root = _make_clean_project(self.tmp)
        (root / "Solution.lean").write_text("module\ntheorem x : True := by sorry\n", encoding="utf-8")
        summary_file = self.tmp / "step_summary.md"
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary_file)}):
            with redirect_stdout(buf):
                rc = cli.main(["ci-check", str(root), "--fast"])
        self.assertEqual(rc, 1)
        self.assertTrue(summary_file.is_file())
        md = summary_file.read_text(encoding="utf-8")
        self.assertIn("## Palomar CI Check (`fast`)", md)
        self.assertIn("| Check | Status | Summary |", md)
        self.assertIn("| Lean proof hygiene | ❌ fail |", md)
        self.assertIn("### Lean proof hygiene (fail)", md)

    def test_cli_argument_parsing(self):
        parser = cli.build_parser()
        args = parser.parse_args(["ci-check", "myproj", "--github-annotations"])
        self.assertEqual(args.command, "ci-check")
        self.assertEqual(args.directory, "myproj")
        self.assertFalse(args.full)
        self.assertTrue(args.github_annotations)
        self.assertFalse(args.no_sandbox)
        self.assertFalse(args.json)

        args_full = parser.parse_args(["ci-check", "--full", "--no-sandbox", "--json"])
        self.assertEqual(args_full.directory, ".")
        self.assertTrue(args_full.full)
        self.assertTrue(args_full.no_sandbox)
        self.assertTrue(args_full.json)

        with self.assertRaises(SystemExit):
            parser.parse_args(["ci-check", "--fast", "--full"])

    def test_full_mode_reuses_leanrun_serial_pipeline(self):
        root = _make_clean_project(self.tmp)
        with (
            mock.patch.object(leanrun, "serial_build", return_value=ui.Result("serial build", "pass", "ok")) as m_build,
            mock.patch.object(leanrun, "ppall_identity", return_value=ui.Result("pp.all identity", "pass", "ok")) as m_pp,
            mock.patch.object(leanrun, "axiom_audit", return_value=ui.Result("axiom audit", "pass", "ok")) as m_ax,
            mock.patch.object(leanrun, "comparator", return_value=ui.Result("lake comparator", "pass", "ok")) as m_cmp,
        ):
            report = ci_check.run_ci_check(root, mode="full", no_sandbox=True, low_mem=True)
        self.assertTrue(report.ok)
        self.assertEqual(report.mode, "full")
        m_build.assert_called_once()
        m_pp.assert_called_once()
        m_ax.assert_called_once()
        m_cmp.assert_called_once()
        self.assertTrue(m_cmp.call_args.kwargs.get("no_sandbox"))

    def test_full_mode_skips_lean_checks_when_build_fails(self):
        root = _make_clean_project(self.tmp)
        with (
            mock.patch.object(leanrun, "serial_build", return_value=ui.Result("serial build", "fail", "compile error")),
            mock.patch.object(leanrun, "ppall_identity") as m_pp,
            mock.patch.object(leanrun, "axiom_audit") as m_ax,
            mock.patch.object(leanrun, "comparator") as m_cmp,
        ):
            report = ci_check.run_ci_check(root, mode="full", low_mem=True)
        self.assertFalse(report.ok)
        m_pp.assert_not_called()
        m_ax.assert_not_called()
        m_cmp.assert_not_called()
        by_name = {r.name: r for r in report.results}
        self.assertEqual(by_name["Lean checks"].status, "skip")

    def test_action_yml_valid_composite_action(self):
        action_file = REPO_ROOT / "action.yml"
        self.assertTrue(action_file.is_file())
        raw = action_file.read_text(encoding="utf-8")
        doc = yamlmini.loads(raw)
        self.assertEqual(doc["runs"]["using"], "composite")
        self.assertIn("directory", doc["inputs"])
        self.assertIn("mode", doc["inputs"])
        self.assertIn("no-sandbox", doc["inputs"])
        self.assertIn('PYTHONPATH="$GITHUB_ACTION_PATH/src" python3 -m palomar_kit ci-check', raw)
        self.assertIn("--github-annotations", raw)


if __name__ == "__main__":
    unittest.main()
