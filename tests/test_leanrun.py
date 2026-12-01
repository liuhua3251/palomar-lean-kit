import json
import os
import unittest
from pathlib import Path
from unittest import mock

from helpers import ToolTestCase

from palomar_kit import leanrun, scaffold


class PureParserTests(unittest.TestCase):
    def test_imports(self):
        text = "module\n\npublic import Mathlib.Data.Nat.Basic\nimport Foo.Bar\nprivate meta import X\n"
        self.assertEqual(leanrun.parse_imports(text), ["Mathlib.Data.Nat.Basic", "Foo.Bar", "X"])

    def test_decl_list_and_filter(self):
        out = "noise\nPALOMARKIT\tdef\tA.f\nPALOMARKIT\ttheorem\tA.t\nPALOMARKIT\ttheorem\tA.lemma\n" \
              "PALOMARKIT\tdef\tA.t.proof_1\nPALOMARKIT\tctor\tA.S.mk\nPALOMARKIT\tdef\tA.S.rec\n"
        decls = leanrun.parse_decl_list(out)
        self.assertEqual(len(decls), 6)
        self.assertEqual(leanrun.comparable_decls(decls, ["A.t"]), [("def", "A.f"), ("theorem", "A.t")])

    def test_split_prints(self):
        out = "PALOMARKIT-BEGIN A.f\ndef A.f : Nat :=\n  1\nPALOMARKIT-BEGIN A.t\nA.t : True\nPALOMARKIT-END\n"
        self.assertEqual(leanrun.split_prints(out), {"A.f": "def A.f : Nat :=\n  1", "A.t": "A.t : True"})

    def test_axioms(self):
        out = ("'A.t' depends on axioms: [propext, Classical.choice, Quot.sound]\n"
               "'A.u' does not depend on any axioms\n")
        self.assertEqual(leanrun.parse_axioms(out),
                         {"A.t": ["propext", "Classical.choice", "Quot.sound"], "A.u": []})


class BuildOrderTests(ToolTestCase):
    def test_topological_order_and_cycles(self):
        root = scaffold.init_project(self.tmp / "p", "Demo", git_init=False).root
        (root / "Demo" / "Extra.lean").write_text("module\npublic import Demo.Basic\n")
        (root / "Demo.lean").write_text("module\npublic import Demo.Basic\npublic import Demo.Extra\n")
        order = leanrun.build_order(root)
        self.assertLess(order.index("Demo.Basic"), order.index("Demo.Extra"))
        self.assertLess(order.index("Demo.Extra"), order.index("Demo"))
        self.assertLess(order.index("Demo"), order.index("Solution"))
        self.assertIn("Challenge", order)
        (root / "Demo" / "Basic.lean").write_text("module\npublic import Demo.Extra\n")
        with self.assertRaises(ValueError):
            leanrun.build_order(root)


class FakeLakeTests(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.root = scaffold.init_project(self.tmp / "p", "Demo", git_init=False).root
        lib = self.root / ".lake/packages/mathlib/.lake/build/lib/lean"
        lib.mkdir(parents=True)
        (lib / "Mathlib.olean").write_bytes(b"x")
        patcher = mock.patch.object(leanrun, "running_lean_processes", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_serial_build_one_module_per_call(self):
        result = leanrun.serial_build(self.root, low_mem=True)
        self.assertEqual(result.status, "pass", result.details)
        calls = self.lake_calls()
        builds = [c["args"] for c in calls if c["args"][0] == "build"]
        self.assertTrue(all(len(args) == 2 for args in builds))  # `lake build <one module>`
        self.assertEqual(calls[-1]["args"], ["--wfail", "build"])
        self.assertTrue(all(c["env_threads"] == "1" for c in calls))

    def test_build_refuses_without_mathlib_or_with_other_lean(self):
        os.remove(self.root / ".lake/packages/mathlib/.lake/build/lib/lean/Mathlib.olean")
        self.assertEqual(leanrun.serial_build(self.root).status, "fail")
        (self.root / ".lake/packages/mathlib/.lake/build/lib/lean/Mathlib.olean").write_bytes(b"x")
        with mock.patch.object(leanrun, "running_lean_processes", return_value=["123 lean"]):
            result = leanrun.serial_build(self.root, low_mem=True)
        self.assertEqual(result.status, "fail")
        self.assertIn("other lean", result.summary)

    def test_build_failure_is_reported(self):
        os.environ["FAKE_LAKE_FAIL"] = "Demo.Basic"
        result = leanrun.serial_build(self.root, low_mem=True)
        self.assertEqual(result.status, "fail")
        self.assertIn("Demo.Basic", result.summary)

    def test_ppall_identity(self):
        ok = leanrun.ppall_identity(self.root, "Challenge", "Solution", ["Foo.main_result"])
        self.assertEqual(ok.status, "pass", ok.details)
        self.assertEqual(ok.details, ["def Foo.size", "theorem Foo.main_result"])
        os.environ["FAKE_DIFF"] = "Foo.size"
        bad = leanrun.ppall_identity(self.root, "Challenge", "Solution", ["Foo.main_result"])
        self.assertEqual((bad.status, bad.details), ("fail", ["Foo.size"]))

    def test_axiom_audit(self):
        allowed = ["propext", "Quot.sound", "Classical.choice"]
        self.assertEqual(leanrun.axiom_audit(self.root, "Solution", ["A.t"], allowed).status, "pass")
        os.environ["FAKE_AXIOMS"] = "propext, sorryAx"
        bad = leanrun.axiom_audit(self.root, "Solution", ["A.t"], allowed)
        self.assertEqual(bad.status, "fail")
        self.assertIn("sorryAx", "\n".join(bad.details))

    def test_comparator_requires_sandbox_or_opt_out(self):
        with mock.patch("shutil.which", side_effect=lambda name, *a, **k: None if name == "bwrap" else
                        str(self.bin / name)):
            skipped = leanrun.comparator(self.root)
            self.assertEqual(skipped.status, "skip")
            ran = leanrun.comparator(self.root, no_sandbox=True)
        self.assertEqual(ran.status, "pass", ran.details)
        call = [c for c in self.lake_calls() if c["args"][0] == "comparator"][-1]["args"]
        self.assertIn("--inadvisably-no-sandbox", call)


if __name__ == "__main__":
    unittest.main()
