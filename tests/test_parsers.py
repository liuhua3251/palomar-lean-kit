import json
import shutil
import subprocess
import unittest

from helpers import FIXTURES  # noqa: F401  (adds src/ to sys.path)

from palomar_kit import tomlmini, util, yamlmini


class ToolchainTests(unittest.TestCase):
    def test_release_sorts_after_release_candidates(self):
        self.assertTrue(util.toolchain_at_least("leanprover/lean4:v4.35.0", "v4.35.0-rc2"))
        self.assertTrue(util.toolchain_at_least("leanprover/lean4:v4.35.0-rc2", "v4.35.0-rc2"))
        self.assertFalse(util.toolchain_at_least("leanprover/lean4:v4.35.0-rc1", "v4.35.0-rc2"))
        self.assertFalse(util.toolchain_at_least("leanprover/lean4:v4.33.1", "v4.35.0-rc2"))
        self.assertTrue(util.toolchain_at_least("leanprover/lean4:v4.36.0", "v4.35.0-rc2"))

    def test_tags_and_garbage(self):
        self.assertEqual(util.toolchain_tag("leanprover/lean4:v4.36.0"), "v4.36.0")
        self.assertIsNone(util.parse_toolchain("leanprover/lean4:nightly-2026-01-01"))
        self.assertFalse(util.toolchain_at_least("garbage", "v4.35.0-rc2"))

    def test_physical_lines(self):
        self.assertEqual(util.physical_lines(""), 0)
        self.assertEqual(util.physical_lines("a\nb\n"), 2)
        self.assertEqual(util.physical_lines("a\nb"), 2)


class YamlTests(unittest.TestCase):
    def test_fixtures_parse(self):
        doc = yamlmini.load(FIXTURES / "formalization-611.yaml")
        self.assertEqual(doc["version"], "v0.4")
        self.assertEqual(doc["classification"]["msc2020"], ["05C69", "05C35"])
        self.assertEqual(doc["status"]["sorry_count"], 0)
        self.assertEqual(doc["status"]["axioms"], [])
        self.assertTrue(doc["project"]["description"].startswith("A complete Lean 4"))
        self.assertNotIn("\n", doc["project"]["description"])  # folded `>-`
        self.assertEqual(len(doc["alignment"]["statements"]), 2)

    @unittest.skipUnless(shutil.which("ruby"), "ruby not installed")
    def test_matches_ruby_yaml(self):
        for name in ("formalization-611.yaml", "formalization-template.yaml"):
            path = FIXTURES / name
            ruby = subprocess.run(["ruby", "-ryaml", "-rjson", "-e",
                                   "puts JSON.generate(YAML.load_file(ARGV[0]))", str(path)],
                                  capture_output=True, text=True, check=True)
            self.assertEqual(yamlmini.load(path), json.loads(ruby.stdout), name)

    def test_scalars_and_blocks(self):
        doc = yamlmini.loads(
            "a: 'it''s'\n"
            "b: \"tab\\tend\"\n"
            "c: [x, \"y, z\", 3]\n"
            "d: |\n  line1\n  line2\n"
            "e: >-\n  one\n  two\n\n  three\n"
            "f:\n- 1\n- two\n"
            "g: https://x.org/a#frag  # comment\n"
            "h: null\n"
            "i:\n  - k: v\n    l: [1, 2]\n")
        self.assertEqual(doc["a"], "it's")
        self.assertEqual(doc["b"], "tab\tend")
        self.assertEqual(doc["c"], ["x", "y, z", 3])
        self.assertEqual(doc["d"], "line1\nline2\n")
        self.assertEqual(doc["e"], "one two\nthree")
        self.assertEqual(doc["f"], [1, "two"])
        self.assertEqual(doc["g"], "https://x.org/a#frag")
        self.assertIsNone(doc["h"])
        self.assertEqual(doc["i"], [{"k": "v", "l": [1, 2]}])

    def test_errors(self):
        for bad in ("a: &anchor 1\n", "a: 1\na: 2\n", "a:\n\tb: 1\n", "a: \"open\n"):
            with self.assertRaises(yamlmini.YamlError, msg=bad):
                yamlmini.loads(bad)


class TomlTests(unittest.TestCase):
    def test_lakefile(self):
        doc = tomlmini.loads((FIXTURES / "lakefile-611.toml").read_text())
        self.assertEqual(doc["name"], "Erdos611")
        self.assertEqual(doc["require"][0]["rev"], "v4.36.0")
        self.assertEqual([lib["name"] for lib in doc["lean_lib"]], ["Erdos611", "Challenge", "Solution"])
        self.assertEqual(doc["lean_lib"][1]["leanOptions"], {"warn": {"sorry": False}})

    def test_multiline_array(self):
        doc = tomlmini.loads('globs = [\n  "A.+",\n  "B",\n]\nx = 1_000\n')
        self.assertEqual(doc, {"globs": ["A.+", "B"], "x": 1000})


if __name__ == "__main__":
    unittest.main()
