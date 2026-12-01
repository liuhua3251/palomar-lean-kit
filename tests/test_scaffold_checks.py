import json
import os
import platform
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import FIXTURES, ToolTestCase

from palomar_kit import checks, scaffold, yamlmini


def make_fake_cache(root: Path, toolchain="leanprover/lean4:v4.36.0") -> Path:
    """A Lake project whose `.lake/packages/mathlib` looks built (a git repo with a tag)."""
    project = root / "cache-src"
    mathlib = project / ".lake" / "packages" / "mathlib"
    (mathlib / ".lake/build/lib/lean").mkdir(parents=True)
    (mathlib / ".lake/build/lib/lean/Mathlib.olean").write_bytes(b"\0" * 4096)
    (mathlib / "lean-toolchain").write_text(toolchain + "\n")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "x"],
                ["git", "tag", "v4.36.0"]):
        subprocess.run(cmd, cwd=mathlib, env=env, check=True, capture_output=True)
    rev = subprocess.run(["git", "rev-parse", "HEAD"], cwd=mathlib, capture_output=True,
                         text=True, check=True).stdout.strip()
    (project / "lake-manifest.json").write_text(json.dumps({
        "version": "1.3.0", "packagesDir": ".lake/packages", "name": "src",
        "packages": [{"url": "https://github.com/leanprover-community/mathlib4", "type": "git",
                      "rev": rev, "name": "mathlib", "inputRev": rev, "inherited": False,
                      "configFile": "lakefile.lean", "manifestFile": "lake-manifest.json",
                      "scope": "", "subDir": None}],
        "lakeDir": ".lake"}))
    return project


class InitTests(ToolTestCase):
    def test_init_without_cache(self):
        report = scaffold.init_project(self.tmp / "proj", "MyProof", git_author="A B <a@b.c>")
        root = report.root
        for name in ("Challenge.lean", "Solution.lean", "MyProof.lean", "MyProof/Basic.lean",
                     "comparator.json", "formalization.yaml", "lakefile.toml", "LICENSE",
                     ".github/workflows/ci.yml", ".github/workflows/palomar-preflight.yml",
                     "scripts/verify-comparator.sh", "scripts/check-lean-sources.py"):
            self.assertTrue((root / name).is_file(), name)
        self.assertEqual((root / "lean-toolchain").read_text().strip(), scaffold.DEFAULT_TOOLCHAIN)
        cfg = json.loads((root / "comparator.json").read_text())
        self.assertEqual(cfg["theorem_names"], ["MyProof.main_result"])
        self.assertTrue(os.access(root / "scripts/verify-comparator.sh", os.X_OK))
        self.assertEqual(subprocess.run(["git", "config", "user.email"], cwd=root, capture_output=True,
                                        text=True).stdout.strip(), "a@b.c")
        self.assertTrue(any("lake update" in n for n in report.notes))
        # The generated project passes every static check except the metadata placeholders.
        results = {r.name: r for r in checks.static_checks(root)}
        self.assertEqual(results["Lean sources"].status, "pass")
        self.assertEqual(results["comparator.json"].status, "pass")
        self.assertEqual(results["Palomar preflight workflow"].status, "pass")
        self.assertEqual(results["formalization.yaml"].status, "fail")
        self.assertIn("TEMPLATE", results["formalization.yaml"].details[0])
        self.assertEqual(results["Lake configuration"].status, "fail")  # no manifest yet

    def test_init_refuses_bad_input(self):
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.init_project(self.tmp / "p", "lowercase")
        (self.tmp / "full").mkdir()
        (self.tmp / "full" / "x").write_text("x")
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.init_project(self.tmp / "full", "Good")

    def test_init_with_cache_clones_packages(self):
        source = make_fake_cache(self.tmp)
        report = scaffold.init_project(self.tmp / "proj", "Demo", mathlib_from=source, git_init=False)
        root = report.root
        cloned = root / ".lake/packages/mathlib/.lake/build/lib/lean/Mathlib.olean"
        self.assertTrue(cloned.is_file())
        self.assertEqual(cloned.read_bytes(), b"\0" * 4096)
        if platform.system() == "Darwin":
            self.assertIn(report.cache_method, ("apfs-clone", "copy"))
        manifest = json.loads((root / "lake-manifest.json").read_text())
        mathlib = manifest["packages"][0]
        self.assertEqual((manifest["name"], mathlib["inputRev"]), ("Demo", "v4.36.0"))
        self.assertIn('rev = "v4.36.0"', (root / "lakefile.toml").read_text())
        results = {r.name: r for r in checks.check_project(root)}
        self.assertEqual(results["Mathlib alignment"].status, "pass")
        self.assertEqual(results["Lake configuration"].status, "pass")

    def test_cache_discovery_and_mismatch(self):
        source = make_fake_cache(self.tmp)
        caches = scaffold.find_caches([self.tmp], max_depth=3)
        self.assertEqual([c.project for c in caches], [source.resolve()])
        self.assertTrue(caches[0].built)
        self.assertIn("v4.36.0", caches[0].tags)
        with self.assertRaises(scaffold.ScaffoldError):
            scaffold.init_project(self.tmp / "p2", "Demo", mathlib_from=source,
                                  toolchain="leanprover/lean4:v4.33.1", git_init=False)


class StaticCheckTests(ToolTestCase):
    def project(self) -> Path:
        root = scaffold.init_project(self.tmp / "proj", "Demo", git_init=False).root
        shutil.copy(FIXTURES / "formalization-611.yaml", root / "formalization.yaml")
        return root

    def test_module_header_detection(self):
        self.assertTrue(checks.has_module_header("/- licence -/\n-- c\nmodule\n"))
        self.assertFalse(checks.has_module_header("/-- doc -/\nmodule\n"))
        self.assertFalse(checks.has_module_header("modules\n"))
        self.assertFalse(checks.has_module_header("import Mathlib\n"))

    def test_sources_limits_and_symlinks(self):
        root = self.project()
        (root / "Demo" / "Big.lean").write_text("module\n" + "-- x\n" * 10_001)
        (root / "Demo" / "NoHeader.lean").write_text("import Mathlib\n")
        os.symlink(root / "Demo" / "Basic.lean", root / "Demo" / "Link.lean")
        (root / "Challenge.lean").write_text("module\n" + "-- x\n" * 1_001)
        result = checks.check_sources(root)
        text = "\n".join(result.details)
        self.assertEqual(result.status, "fail")
        self.assertIn("Big.lean: 10002 lines", text)
        self.assertIn("NoHeader.lean: must start with the `module`", text)
        self.assertIn("Link.lean: must be a regular Lean file", text)
        self.assertIn("Challenge limit of 1,000", text)

    def test_comparator_rules(self):
        root = self.project()
        cfg = json.loads((root / "comparator.json").read_text())
        cfg["permitted_axioms"].append("sorryAx")
        cfg["extra"] = 1
        (root / "comparator.json").write_text(json.dumps(cfg))
        result = checks.check_comparator(root)
        self.assertEqual(result.status, "fail")
        self.assertTrue(any("permitted_axioms" in d for d in result.details))
        self.assertTrue(any("not accepted" in d for d in result.details))

    def test_toolchain_minimum(self):
        root = self.project()
        (root / "lean-toolchain").write_text("leanprover/lean4:v4.33.1\n")
        results = {r.name: r for r in checks.check_project(root)}
        self.assertEqual(results["toolchain"].status, "fail")

    def test_metadata_ok_and_broken(self):
        root = self.project()
        cfg = {"theorem_names": ["Erdos611.erdos_611.variants.bollobas_erdos"]}
        self.assertEqual(checks.check_metadata(root, comparator=cfg).status, "pass")
        doc = (root / "formalization.yaml").read_text()
        doc = doc.replace("relationship: \"independently-proves\"", "relationship: \"proves\"")
        doc = doc.replace("sorry_count: 0", "sorry_count: \"0\"")
        doc = doc.replace('msc2020: ["05C69", "05C35"]', 'msc2020: ["5C69"]')
        (root / "formalization.yaml").write_text(doc)
        result = checks.check_metadata(root, comparator={"theorem_names": ["Not.aligned"]})
        text = "\n".join(result.details)
        self.assertEqual(result.status, "fail")
        self.assertIn("relationship 'proves'", text)
        self.assertIn("sorry_count must be an unquoted", text)
        self.assertIn("msc2020", text)
        self.assertIn("does not mention compared theorem Not.aligned", text)

    def test_workflow_pin_check(self):
        root = self.project()
        wf = root / ".github/workflows/palomar-preflight.yml"
        wf.write_text(wf.read_text().replace("request_id: ", "request_id: BAD-"))
        result = checks.check_workflows(root)
        self.assertEqual(result.status, "fail")
        self.assertTrue(any("request_id" in d for d in result.details))


if __name__ == "__main__":
    unittest.main()
