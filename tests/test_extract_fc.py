import argparse
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from palomar_kit import checks, extract_fc


WAVE5_PATH = Path("/Users/bai/Desktop/oss-gemini-hub/wave5_candidates_detailed.md")

SAMPLE_CANDIDATE_FALLBACK = """\
module

public import FormalConjecturesUtil
@[expose] public section
namespace Erdos1139
@[category research solved, question, AMS 11, formal_proof using lean4 at
  "https://palomar-registry.org/entry.html?id=PALOMAR-2026-11-24-000011"]
theorem erdos_1139 :
    letI u := Nat.nth (fun n ↦ 0 < n ∧ Ω n ≤ 2)
    atTop.limsup (fun k : ℕ ↦ (((u (k + 1) : ℝ) - (u k : ℝ)) / Real.log (↑k + 1) : EReal)) = ⊤ := by
  sorry
end Erdos1139
"""


class ExtractFcTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _write_lean(self, name: str, content: str) -> Path:
        p = self.tmp / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_01_strip_fc_attributes_options_and_import_keep_other_attrs(self):
        src = self._write_lean("sample.lean", """\
/-
Copyright 2026
-/
module

public import FormalConjecturesUtil
public import Mathlib.Data.Nat.Basic

@[expose] public section

namespace Demo

set_option linter.style.formal_proof_palomar false in
/-- Docstring for demo_thm. -/
@[simp, category research solved, question, AMS 11, formal_proof using lean4 at "https://example.com"]
theorem demo_thm (n : ℕ) : n = n := by
  sorry

end Demo
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual(len(res.declarations), 1)
        d = res.declarations[0]
        self.assertEqual(d.name, "demo_thm")
        self.assertEqual(d.full_name, "Demo.demo_thm")
        self.assertEqual(d.kind, "theorem")
        self.assertEqual(d.namespace, "Demo")
        self.assertTrue(d.has_sorry)
        self.assertIn("simp", d.attributes)
        self.assertIn("category research solved", d.attributes)
        self.assertIn("AMS 11", d.attributes)

        self.assertNotIn("FormalConjecturesUtil", res.challenge_lean)
        self.assertNotIn("linter.style.formal_proof_palomar", res.challenge_lean)
        self.assertNotIn("@[category", res.challenge_lean)
        self.assertNotIn("AMS 11", res.challenge_lean)
        self.assertNotIn("formal_proof", res.challenge_lean)
        self.assertIn("@[simp]", res.challenge_lean)
        self.assertIn("public import Mathlib.Data.Nat.Basic", res.challenge_lean)
        self.assertIn("by\n  sorry", res.challenge_lean)

    def test_02_multiline_attributes_and_brackets_in_strings(self):
        src = self._write_lean("multiline.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace Erdos1090

set_option linter.style.formal_proof_palomar false in
/--
Project $[k]^n$ into $\\mathbb{R}^2$.
-/
@[category research solved,
  question,
  AMS 5,
  formal_proof using lean4 at
    "https://github.com/example/blob/main/src/[k].lean"]
theorem erdos_1090 (k : ℕ) : k = k := by
  sorry

end Erdos1090
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual([d.full_name for d in res.declarations], ["Erdos1090.erdos_1090"])
        self.assertNotIn("@[category", res.challenge_lean)
        self.assertNotIn("https://github.com/example", res.challenge_lean)
        self.assertIn("Project $[k]^n$", res.challenge_lean)
        self.assertIn("theorem erdos_1090 (k : ℕ) : k = k := by\n  sorry", res.challenge_lean)

    def test_03_ignores_false_matches_inside_comments_docstrings_and_strings(self):
        src = self._write_lean("comments.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace RealNS

-- namespace FakeNS
-- @[category fake]
-- theorem fake_comment : True := by sorry
/-
nested /- namespace FakeNested -/
public import FormalConjecturesUtil
set_option linter.style.formal_proof_palomar true
theorem fake_block : Real = Real := by sorry
-/

/--
Mentions `theorem fake_doc : Finset ℕ := sorry`, `namespace FakeDoc`,
`@[category research open]`, and `EuclideanSpace`.
-/
@[category research solved, AMS 1]
theorem real_thm :
    let s := "namespace FakeStr theorem fake_str sorry SimpleGraph"
    s = s := by
  -- inner comment mentioning sorry
  exact rfl

end RealNS
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual(len(res.declarations), 1)
        d = res.declarations[0]
        self.assertEqual(d.full_name, "RealNS.real_thm")
        self.assertFalse(d.has_sorry)
        self.assertNotIn("Mathlib.Data.Finset.Basic", res.suggested_imports)
        self.assertNotIn("Mathlib.Analysis.InnerProductSpace.PiL2", res.suggested_imports)
        self.assertNotIn("Mathlib.Combinatorics.SimpleGraph.Basic", res.suggested_imports)
        self.assertIn("namespace FakeDoc", res.challenge_lean)
        self.assertIn("theorem fake_str", res.challenge_lean)
        self.assertEqual(res.comparator_json["theorem_names"], ["RealNS.real_thm"])

    def test_04_nested_namespaces_sections_and_ends(self):
        src = self._write_lean("nested.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

theorem top_thm : True := by sorry

namespace Outer.Mid
section Helper
theorem inner_thm : True := by sorry
end Helper

namespace Inner
theorem deep_thm.variants.a : True := by sorry
end

theorem mid_thm : True := by sorry
end Outer.Mid

theorem after_thm : True := by sorry
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual(
            [(d.namespace, d.name, d.full_name) for d in res.declarations],
            [
                ("", "top_thm", "top_thm"),
                ("Outer.Mid", "inner_thm", "Outer.Mid.inner_thm"),
                ("Outer.Mid.Inner", "deep_thm.variants.a", "Outer.Mid.Inner.deep_thm.variants.a"),
                ("Outer.Mid", "mid_thm", "Outer.Mid.mid_thm"),
                ("", "after_thm", "after_thm"),
            ],
        )
        self.assertEqual(
            res.comparator_json["theorem_names"],
            [
                "top_thm",
                "Outer.Mid.inner_thm",
                "Outer.Mid.Inner.deep_thm.variants.a",
                "Outer.Mid.mid_thm",
                "after_thm",
            ],
        )

    def test_05_single_theorem_filter_keeps_helper_defs_and_prunes_siblings(self):
        src = self._write_lean("multi.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace Erdos1107

def UnusedHelper (n : ℕ) : Prop := n > 0
def SumOfRPowerful (r n : ℕ) : Prop := r + n > 0

@[category research open, AMS 11]
theorem erdos_1107 : ∀ r ≥ 2, SumOfRPowerful r 1 := by
  sorry

namespace Sub
@[category research solved, AMS 11]
theorem erdos_1107.variants.two : SumOfRPowerful 2 1 := by
  sorry
end Sub

namespace Sibling
theorem other_thm : UnusedHelper 1 := by
  sorry
end Sibling

end Erdos1107
""")
        res = extract_fc.extract_fc_file(src, theorem="erdos_1107.variants.two")
        self.assertEqual([d.full_name for d in res.declarations], ["Erdos1107.Sub.erdos_1107.variants.two"])
        self.assertEqual(res.comparator_json["theorem_names"], ["Erdos1107.Sub.erdos_1107.variants.two"])
        self.assertIn("def SumOfRPowerful", res.challenge_lean)
        self.assertNotIn("UnusedHelper", res.challenge_lean)
        self.assertNotIn("theorem erdos_1107 :", res.challenge_lean)
        self.assertNotIn("namespace Sibling", res.challenge_lean)

        # Also works with fully-qualified theorem name
        res_full = extract_fc.extract_fc_file(src, theorem="Erdos1107.Sub.erdos_1107.variants.two")
        self.assertEqual(res_full.comparator_json["theorem_names"], ["Erdos1107.Sub.erdos_1107.variants.two"])

        with self.assertRaises(ValueError):
            extract_fc.extract_fc_file(src, theorem="nonexistent_thm")

    def test_06_sorry_vs_proved_detection_and_letI_signature(self):
        src = self._write_lean("proved_and_sorry.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace TestNS

theorem proved_rfl (n : ℕ) : n = n := rfl

theorem proved_by (n : ℕ) : n + 0 = n := by
  simp

theorem open_letI (n : ℕ) :
    letI m := n + 1
    m > 0 := by
  sorry

end TestNS
""")
        res = extract_fc.extract_fc_file(src)
        by_name = {d.name: d for d in res.declarations}
        self.assertFalse(by_name["proved_rfl"].has_sorry)
        self.assertFalse(by_name["proved_by"].has_sorry)
        self.assertTrue(by_name["open_letI"].has_sorry)

        # Challenge.lean and Solution.lean stub split `open_letI` at proof `:=`, NOT `letI m :=`!
        self.assertIn("letI m := n + 1\n    m > 0 := by\n  sorry", res.solution_stub)
        self.assertIn("theorem proved_by (n : ℕ) : n + 0 = n := by\n  sorry", res.challenge_lean)
        self.assertIn("theorem proved_rfl (n : ℕ) : n = n := by\n  sorry", res.solution_stub)

    def test_07_for_mathlib_symbol_detection(self):
        fc_root = self.tmp / "fc_repo"
        self._write_lean(
            "fc_repo/FormalConjecturesForMathlib/Data/Nat/Full.lean",
            "namespace Nat\ndef Full (r x : ℕ) : Prop := True\nend Nat\n",
        )
        self._write_lean(
            "fc_repo/FormalConjecturesForMathlib/Data/Set/Density.lean",
            "def Set.upperDensity (A : Set ℕ) : ℝ := 0\n"
            "def Set.HasDensity (A : Set ℕ) (d : ℝ) : Prop := True\n",
        )
        self._write_lean(
            "fc_repo/FormalConjecturesForMathlib/Combinatorics/Graph.lean",
            "namespace SimpleGraph.Subgraph\ndef IsBalanced (G : Type) (D : ℕ) : Prop := True\nend SimpleGraph.Subgraph\n",
        )
        self._write_lean(
            "fc_repo/FormalConjecturesForMathlib/Unused/Other.lean",
            "def NeverUsedSymbol : Prop := True\n",
        )

        src = self._write_lean("target.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace TestFM

def LocalDef (n : ℕ) : Prop := n = n

@[category research solved, AMS 5]
theorem target_thm (A : Set ℕ) (G : Type) :
    LocalDef 1 ∧ Nat.Full 2 4 ∧ A.upperDensity > 0 ∧
    {n : ℕ | n > 0}.HasDensity 0 ∧ IsBalanced G 3 := by
  sorry

end TestFM
""")
        res = extract_fc.extract_fc_file(src, fc_root=fc_root)
        self.assertEqual(
            res.for_mathlib_refs,
            ["Nat.Full", "Set.HasDensity", "Set.upperDensity", "SimpleGraph.Subgraph.IsBalanced"],
        )
        self.assertNotIn("LocalDef", res.for_mathlib_refs)
        self.assertNotIn("NeverUsedSymbol", res.for_mathlib_refs)
        self.assertTrue(any("FormalConjecturesForMathlib" in n for n in res.notes))

    def test_08_suggested_minimal_mathlib_imports(self):
        src = self._write_lean("imports_all.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

theorem all_rules
    (x : Real) (y : ℝ)
    (v : EuclideanSpace ℝ (Fin 3))
    (c : Cardinal)
    (f : ℝ → ℝ)
    (s : Finset ℕ)
    (G : SimpleGraph ℕ) :
    Real.sqrt x ≥ 0 ∧ Monotone f ∧ #c = 𝔠 ∧ ℵ_ 0 = ℵ_ 0 := by
  sorry
""")
        res = extract_fc.extract_fc_file(src)
        expected = [
            "Mathlib.Basic.Real.Basic",
            "Mathlib.Analysis.Real.Sqrt",
            "Mathlib.Analysis.InnerProductSpace.PiL2",
            "Mathlib.SetTheory.Cardinal.Continuum",
            "Mathlib.Order.Monotone.Basic",
            "Mathlib.Data.Finset.Basic",
            "Mathlib.Combinatorics.SimpleGraph.Basic",
        ]
        self.assertEqual(res.suggested_imports, expected)

    def test_09_suggested_imports_sqrt_only_and_fallback_note_for_custom_defs(self):
        src = self._write_lean("custom_only.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

def MyCustomPred (n : ℕ) : Prop := n = n

theorem t (n : ℕ) : MyCustomPred n := by
  sorry
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual(res.suggested_imports, ["Mathlib"])
        self.assertTrue(any("Custom local definitions remain" in n for n in res.notes))
        self.assertIn("-- NOTE: Custom local definitions remain", res.challenge_lean)

        src_sqrt = self._write_lean("sqrt_only.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section
theorem s : Real.sqrt 4 = 2 := by sorry
""")
        res_sqrt = extract_fc.extract_fc_file(src_sqrt)
        self.assertEqual(res_sqrt.suggested_imports, ["Mathlib.Analysis.Real.Sqrt"])

    def test_10_comparator_json_and_lean_v4_36_structure(self):
        src = self._write_lean("comp.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace Erdos42
@[category research solved, AMS 11]
theorem erdos_42 (x : ℝ) : x = x := by
  sorry
end Erdos42
""")
        res = extract_fc.extract_fc_file(src)
        self.assertEqual(
            res.comparator_json,
            {
                "challenge_module": "Challenge",
                "solution_module": "Solution",
                "theorem_names": ["Erdos42.erdos_42"],
                "definition_names": [],
                "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
            },
        )
        self.assertTrue(res.challenge_lean.startswith("module\n"))
        self.assertIn("public import Mathlib.Basic.Real.Basic", res.challenge_lean)
        self.assertIn("@[expose] public section", res.challenge_lean)
        self.assertTrue(res.solution_stub.startswith("module\n"))
        self.assertIn("@[expose] public section", res.solution_stub)

    def test_11_write_extract_outputs_passes_palomar_static_checks(self):
        src = self._write_lean("out_test.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section

namespace Erdos99
@[category research solved, AMS 5]
theorem erdos_99 (s : Finset ℕ) : s = s := by
  sorry
end Erdos99
""")
        res = extract_fc.extract_fc_file(src)
        out_dir = self.tmp / "out_proj"
        c_path, s_path, j_path = extract_fc.write_extract_outputs(res, out_dir)
        self.assertTrue(c_path.is_file())
        self.assertTrue(s_path.is_file())
        self.assertTrue(j_path.is_file())
        self.assertEqual(json.loads(j_path.read_text(encoding="utf-8")), res.comparator_json)

        src_check = checks.check_sources(out_dir)
        comp_check = checks.check_comparator(out_dir)
        self.assertEqual(src_check.status, "pass", src_check.details)
        self.assertEqual(comp_check.status, "pass", comp_check.details)

    def test_12_cli_wiring_helper_json_and_dry_run(self):
        src = self._write_lean("cli_case.lean", """\
module
public import FormalConjecturesUtil
@[expose] public section
namespace Erdos7
@[category research solved, AMS 11]
theorem erdos_7 (f : ℝ → ℝ) : Monotone f → Monotone f := by
  sorry
end Erdos7
""")
        parser = argparse.ArgumentParser(prog="palomar-kit")
        sub = parser.add_subparsers(dest="command")
        extract_fc.register_subparser(sub)

        out_dir = self.tmp / "cli_out"
        buf = io.StringIO()
        args = parser.parse_args(["extract-fc", str(src), "-o", str(out_dir), "--dry-run", "--json"])
        with redirect_stdout(buf):
            rc = args.func(args)
        self.assertEqual(rc, 0)
        self.assertFalse(out_dir.exists())
        data = json.loads(buf.getvalue())
        self.assertEqual(data["comparator_json"]["theorem_names"], ["Erdos7.erdos_7"])
        self.assertEqual(
            data["suggested_imports"],
            ["Mathlib.Basic.Real.Basic", "Mathlib.Order.Monotone.Basic"],
        )

        # Actually write when --dry-run is omitted
        args2 = parser.parse_args(["extract-fc", str(src), "-o", str(out_dir)])
        with redirect_stdout(io.StringIO()):
            rc2 = args2.func(args2)
        self.assertEqual(rc2, 0)
        self.assertTrue((out_dir / "Challenge.lean").is_file())
        self.assertTrue((out_dir / "Solution.lean").is_file())
        self.assertTrue((out_dir / "comparator.json").is_file())

    def test_13_wave5_candidates_detailed_snippets(self):
        if WAVE5_PATH.is_file():
            md_text = WAVE5_PATH.read_text(encoding="utf-8")
            snippets = re.findall(r"```lean\n(.*?)```", md_text, re.S)
            self.assertGreaterEqual(len(snippets), 10)
        else:
            snippets = [SAMPLE_CANDIDATE_FALLBACK]

        parsed_theorems = []
        for idx, snippet in enumerate(snippets):
            p = self._write_lean(f"wave5_{idx}.lean", snippet)
            res = extract_fc.extract_fc_file(p)
            self.assertNotIn("FormalConjecturesUtil", res.challenge_lean)
            self.assertNotIn("@[category", res.challenge_lean)
            self.assertNotIn("linter.style.formal_proof_palomar", res.challenge_lean)
            self.assertTrue(res.comparator_json["theorem_names"], f"no theorems in snippet {idx}")
            parsed_theorems.extend(res.comparator_json["theorem_names"])

        if WAVE5_PATH.is_file():
            self.assertIn("Erdos1139.erdos_1139", parsed_theorems)
            self.assertIn("Erdos1090.erdos_1090", parsed_theorems)
            self.assertIn("Erdos1125.erdos_1125", parsed_theorems)
            self.assertIn("Erdos1196.erdos_1196", parsed_theorems)
            self.assertIn("Erdos1024.erdos_1024", parsed_theorems)
            self.assertIn("Erdos1077.erdos_1077", parsed_theorems)
            self.assertIn("Erdos1107.erdos_1107.variants.two", parsed_theorems)
            self.assertIn("Erdos1106.erdos_1106.parts.i", parsed_theorems)

            # Check specific wave5 details on 1077 (open scoped Classical in + Finset + SimpleGraph)
            p1077 = self._write_lean("wave5_7.lean", snippets[7])
            r1077 = extract_fc.extract_fc_file(p1077)
            self.assertIn("open scoped Classical in", r1077.challenge_lean)
            self.assertIn("Mathlib.Data.Finset.Basic", r1077.suggested_imports)
            self.assertIn("Mathlib.Combinatorics.SimpleGraph.Basic", r1077.suggested_imports)


if __name__ == "__main__":
    unittest.main()
