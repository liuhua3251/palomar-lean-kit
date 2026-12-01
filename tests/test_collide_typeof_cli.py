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

    # -- concatenation repairs: duplicate `universe` names and scopes left open

    def write_lib(self, files):
        lib = self.tmp / "Lib"
        lib.mkdir(exist_ok=True)
        paths = []
        for name, text in files:
            (lib / name).write_text(text)
            paths.append(lib / name)
        return paths

    @staticmethod
    def active_universes(text):
        """`universe` commands outside comments, as lists of names."""
        return [line.split()[1:] for line in typeof.blank_comments(text).splitlines()
                if line.strip().startswith("universe")]

    def assert_valid_scopes(self, text):
        """The output is balanced and a fixed point: a fresh pass drops nothing more."""
        tracker = typeof.ScopeTracker()
        self.assertEqual(tracker.feed(text), text)
        self.assertEqual(tracker.depth, 0)

    def test_top_level_universe_in_several_files(self):
        # The erdos-623 bug: every file declares `universe u` at top level.
        paths = self.write_lib([
            ("A.lean", "import Mathlib.Logic.Basic\nuniverse u\nnamespace Lib\n"
                       "def idA (α : Sort u) (a : α) : α := a\nend Lib\n"),
            ("B.lean", "import Lib.A\nuniverse u v\nnamespace Lib\n"
                       "def arrowB (α : Sort u) (β : Sort v) : Sort (imax u v) := α → β\nend Lib\n"),
            ("C.lean", "import Lib.B\n/-- A docstring mentioning\nuniverse u\nend -/\nuniverse u -- again\n"
                       "theorem Lib.c : True := trivial\n"),
        ])
        text = typeof.build_transfer(paths, ["Up.Mod"], [("Up.c", "Lib.c")], ["Lib"])
        self.assertEqual(self.active_universes(text), [["u"], ["v"]])
        self.assertIn("universe v /- palomar-kit typeof: duplicate `universe u` dropped -/", text)
        self.assertIn("/- palomar-kit typeof: duplicate `universe u` dropped -/ -- again", text)
        self.assertIn("universe u\nend -/", text)      # the docstring is untouched
        self.assertIn("def arrowB (α : Sort u) (β : Sort v)", text)
        self.assert_valid_scopes(text)

    def test_module_files_with_universe_before_and_after_public_section(self):
        # Module files: `@[expose] public section` becomes a per-file `section`, closed at the
        # end of the file; a `universe` before it is at top level and must be declared once.
        header = "module\n\npublic import Mathlib.Logic.Basic\n"
        paths = self.write_lib([
            ("Pointing.lean", header + "universe u\n\n@[expose] public section\n\nopen Set\n\n"
                              "namespace SetMapping\ntheorem p : True := trivial\nend SetMapping\n"),
            ("Encoding.lean", "module\n\npublic import Lib.Pointing\n\n@[expose] public section\n\n"
                              "universe u\n\nnamespace SetMapping\ntheorem e : True := trivial\n"
                              "end SetMapping\n"),
            ("Main.lean", "module\n\npublic import Lib.Encoding\nuniverse u\n@[expose] public section\n"
                          "namespace SetMapping\ntheorem m : True := trivial\nend SetMapping\n"),
        ])
        text = typeof.build_transfer(paths, ["Up.Mod"], [("Up.m", "SetMapping.m")], ["Lib"])
        self.assertEqual(self.active_universes(text), [["u"]])
        self.assertEqual(text.count("duplicate `universe u` dropped"), 2)
        self.assertEqual(text.count("\nsection\n"), 3)
        self.assertEqual(text.count("-- end of file: close the scopes it left open\nend\n"), 3)
        self.assert_valid_scopes(text)

    def test_universe_inside_closed_namespaces_is_kept(self):
        # The layout erdos-623 actually uses: each `universe u` lives in `namespace … end`.
        body = "module\npublic import Mathlib.Logic.Basic\n@[expose] public section\nnamespace SetMapping\n" \
               "universe u\ntheorem {n} : True := trivial\nend SetMapping\n"
        paths = self.write_lib([(f"{n}.lean", body.replace("{n}", n.lower())) for n in ("P", "E", "M")])
        text = typeof.build_transfer(paths, ["Up"], [("Up.m", "SetMapping.m")], ["Lib"])
        self.assertEqual(self.active_universes(text), [["u"], ["u"], ["u"]])
        self.assertNotIn("dropped", text)
        self.assert_valid_scopes(text)

    def test_nested_and_scoped_duplicates(self):
        paths = self.write_lib([
            ("A.lean", "universe u\ntheorem Lib.a : True := trivial\n"),
            ("B.lean", "namespace X\nuniverse u w\ntheorem b : True := trivial\nend X\n"
                       "universe u in\ntheorem Lib.b2 (α : Sort u) : α → α := id\n"
                       "universe z in\ntheorem Lib.b3 (α : Sort z) : α → α := id\n"),
        ])
        text = typeof.build_transfer(paths, ["Up"], [("Up.a", "Lib.a")], ["Lib"])
        self.assertIn("universe w /- palomar-kit typeof: duplicate `universe u` dropped -/", text)
        self.assertIn("/- palomar-kit typeof: duplicate `universe u` dropped -/\n"
                      "theorem Lib.b2 (α : Sort u)", text)
        self.assertIn("universe z in\ntheorem Lib.b3", text)
        self.assertEqual(self.active_universes(text), [["u"], ["w"], ["z", "in"]])
        self.assert_valid_scopes(text)

    def test_scopes_left_open_are_closed_per_file(self):
        paths = self.write_lib([
            ("A.lean", "noncomputable section\nnamespace Foo.Bar\nuniverse u\ndef a : Nat := 1\n"),
            ("B.lean", "universe u\ndef Lib.b : Nat := Foo.Bar.a\n"),
        ])
        text = typeof.build_transfer(paths, ["Up"], [("Up.b", "Lib.b")], ["Lib"])
        self.assertIn("def a : Nat := 1\n-- end of file: close the scopes it left open\n"
                      "end Bar\nend Foo\nend\n", text)
        self.assertEqual(self.active_universes(text), [["u"], ["u"]])  # B is back at top level
        self.assert_valid_scopes(text)

    def test_blank_comments(self):
        source = ('/- outer /- nested -/ still\nend -/ x -- end\n'
                  's := "a /- not a comment" ++ "q\\"" \nc := \'"\' ++ h\'\n/-- doc\nuniverse u -/\n')
        blanked = typeof.blank_comments(source)
        self.assertEqual(len(blanked), len(source))
        self.assertEqual([len(l) for l in blanked.split("\n")], [len(l) for l in source.split("\n")])
        self.assertEqual(blanked.split(), ["x", "s", ":=", "++", "c", ":=", "++", "h'"])

    def test_cli_typeof_writes_one_universe(self):
        paths = self.write_lib([("A.lean", "universe u\ntheorem Lib.a : True := trivial\n"),
                                ("B.lean", "universe u\ntheorem Lib.b : True := trivial\n")])
        out = self.tmp / "T.lean"
        with redirect_stdout(io.StringIO()):
            code = cli.main(["typeof", "--lib", str(paths[0]), "--lib", str(paths[1]),
                             "--upstream-import", "Up.Mod", "--pair", "Up.b=Lib.b", "-o", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(self.active_universes(out.read_text()), [["u"]])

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
