import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import ROOT, FakePalomar, ToolTestCase

from palomar_kit import api, cli, collide, typeof


class CollideTests(ToolTestCase):
    def test_three_way_report(self):
        with FakePalomar() as server:
            report = collide.collide(["erdos_30"], api.PalomarClient(server.url, server.url), api.Gh())
        self.assertEqual(len(report.palomar), 2)
        self.assertEqual([h.flagged for h in report.palomar], [True, False])  # theorem-name match first
        self.assertTrue(report.formal_conjectures[0].flagged)       # "add formal_proof links …"
        self.assertFalse(report.formal_conjectures[1].flagged)      # plain issue title
        titles = [h.title for h in report.aggregators]
        self.assertIn("lefttosolve2/open-math-agents: proofs/Erdos30.erdos_30.variants.lindstrom.lean", titles)
        self.assertIn("someone/proofs: Erdos30.lean", titles)
        self.assertFalse(any("formal-conjectures" in t for t in titles))  # upstream itself excluded
        self.assertTrue(report.collision_likely)

    def test_cli_json_and_palomar_only(self):
        with FakePalomar() as server:
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["collide", "erdos_30", "--json", "--no-gh",
                                 "--submit-url", server.url, "--data-url", server.url])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual([h["flagged"] for h in data["palomar"]], [True, False])
        self.assertTrue(any("not authenticated" in e for e in data["errors"]))


class TypeofTests(ToolTestCase):
    def test_transfer_generation(self):
        lib = self.tmp / "Lib"
        lib.mkdir()
        (lib / "A.lean").write_text("/-\nCopyright\n-/\nmodule\n\npublic import Mathlib.Data.Nat.Basic\n"
                                    "@[expose] public section\n/-! # Doc -/\nnamespace Lib\n"
                                    "theorem t : 1 = 1 := rfl\nend Lib\n")
        (lib / "B.lean").write_text("module\npublic import Lib.A\npublic import Mathlib.Order.Basic\n"
                                    "public section\ntheorem Lib.u : 2 = 2 := rfl\n")
        text = typeof.build_transfer([lib / "A.lean", lib / "B.lean"], ["Upstream.Mod"],
                                     [("Up.t", "Lib.t"), ("Up.u", "Lib.u")], ["Lib"])
        lines = text.splitlines()
        self.assertIn("import Upstream.Mod", lines)
        self.assertIn("import Mathlib.Data.Nat.Basic", lines)
        self.assertIn("import Mathlib.Order.Basic", lines)
        self.assertNotIn("import Lib.A", lines)
        self.assertNotIn("module", lines)
        self.assertFalse(any("public section" in line for line in lines))
        self.assertNotIn("/-!", text)
        self.assertIn("theorem transfer_2 : type_of% @Up.u :=", text)
        self.assertIn("#print axioms PalomarTransfer.transfer_1", text)
        with self.assertRaises(ValueError):
            typeof.parse_pair("no-equals")

    def test_term_expansion_and_normalization(self):
        self.assertEqual(collide.expand_terms(["erdos_611"]),
                         ["erdos_611", "ErdosProblems/611", "Erdős Problem 611"])
        self.assertEqual(collide.normalize("Erdős_Problem-30"), "erdos problem 30")


class CliTests(ToolTestCase):
    def test_every_subcommand_has_help(self):
        commands = ["init", "cache", "check", "submit", "status", "review", "register", "withdraw",
                    "submissions", "search", "collide", "typeof", "doctor"]
        for command in commands:
            proc = subprocess.run([sys.executable, "-m", "palomar_kit", command, "--help"],
                                  env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{command}: {proc.stderr}")

    def test_launcher_script_and_version(self):
        proc = subprocess.run([str(ROOT / "bin" / "palomar-kit"), "--version"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("palomar-kit", proc.stdout)

    def test_init_then_check_json(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["init", str(self.tmp / "p"), "--name", "Demo", "--no-git"]), 0)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["check", str(self.tmp / "p"), "--json"])
        report = json.loads(out.getvalue())
        self.assertEqual(code, 1)  # TEMPLATE metadata and the missing manifest are reported
        failing = {r["name"] for r in report["results"] if r["status"] == "fail"}
        self.assertEqual(failing, {"formalization.yaml", "Lake configuration"})

    def test_doctor_runs(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertIn(cli.main(["doctor"]), (0, 1))
        self.assertIn("Palomar minimum toolchain", out.getvalue())


@unittest.skipUnless(os.environ.get("PALOMAR_KIT_IT_PROJECT"), "set PALOMAR_KIT_IT_PROJECT to a built project")
class IntegrationTests(unittest.TestCase):
    """Real Lean run: PALOMAR_KIT_IT_PROJECT=/path/to/project python3 -m unittest …"""

    def test_full_check(self):
        args = ["check", os.environ["PALOMAR_KIT_IT_PROJECT"], "--full", "--json"]
        if os.environ.get("PALOMAR_KIT_IT_NO_SANDBOX"):
            args.append("--no-sandbox")
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(args)
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
