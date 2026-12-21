"""The release step must refuse a benchmark that was made on other code.

Every case runs the shipped command in a temporary Git repository holding a copy of this
one, with the same two commits a real release has: the code, then the evidence made on it.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_audit_round_5 import git, load_eval_runner  # noqa: E402

BENCHMARK = "evals/results/benchmark.json"
RUNNER = "scripts/truedev_workflow.py"
STEPS = "skills/lifecycle/references/steps.md"


class EvidenceProvenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.template = Path(cls.temp.name).resolve() / "template"
        for name in git(ROOT, "ls-files", "-z").stdout.split("\0"):
            if name and (ROOT / name).is_file():
                target = cls.template / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
        git(cls.template, "init", "-b", "main")
        for key, value in (("user.email", "test@example.invalid"), ("user.name", "T"), ("gc.auto", "0")):
            git(cls.template, "config", key, value)
        cls.commit_all(cls.template, "code")
        cls.code = git(cls.template, "rev-parse", "HEAD").stdout.strip()
        cls.record(cls.template, cls.code)

    @staticmethod
    def commit_all(root: Path, message: str) -> None:
        git(root, "add", "-A")
        git(root, "commit", "-m", message)

    @classmethod
    def record(cls, root: Path, commit: str) -> None:
        path = root / BENCHMARK
        data = json.loads(path.read_text(encoding="utf-8"))
        data["metadata"]["source_commit"] = commit
        path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        cls.commit_all(root, "evidence")

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        shutil.copytree(self.template, self.root)

    def append(self, name: str, text: str = "\n<!-- changed -->\n") -> None:
        with (self.root / name).open("a", encoding="utf-8") as handle:
            handle.write(text)

    def validate(self, *args: str, root: Path | None = None) -> tuple[int, str]:
        result = subprocess.run(
            [sys.executable, "-B", str((root or self.root) / "scripts" / "validate_release.py"), *args],
            capture_output=True, text=True, encoding="utf-8",
        )
        return result.returncode, result.stdout + result.stderr

    def assert_refused(self, *expected: str, root: Path | None = None) -> None:
        code, output = self.validate("--require-current-evidence", root=root)
        self.assertEqual(code, 2, output)
        self.assertNotIn("Traceback", output)
        for text in (*expected, "rerun the eval suite"):
            self.assertIn(text, output)

    def test_evidence_made_on_the_released_code_passes(self) -> None:
        self.assertEqual(self.validate("--require-current-evidence"), (
            0, "Release validation passed for truedev-workflow "
            + json.loads((ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"] + ".\n",
        ))

    def test_a_committed_change_to_an_eval_input_is_refused_by_name(self) -> None:
        for name in (RUNNER, STEPS, "evals/plugin/evals.json", "evals/run_release_evals.py",
                     "evals/grade_release_evals.py", "evals/grading-schema.json"):
            with self.subTest(changed=name):
                self.append(name, "\n")
                self.commit_all(self.root, "change")
                self.assert_refused(name, self.code)
                git(self.root, "revert", "--no-edit", "HEAD")
                self.assertEqual(self.validate("--require-current-evidence")[0], 0)

    def test_a_deleted_skill_reference_is_refused(self) -> None:
        git(self.root, "rm", STEPS)
        git(self.root, "commit", "-m", "drop")
        self.assert_refused(STEPS)

    def test_an_uncommitted_change_is_refused(self) -> None:
        self.append(STEPS)
        self.assert_refused(STEPS)
        git(self.root, "add", STEPS)
        self.assert_refused(STEPS)

    def test_an_untracked_skill_reference_is_refused(self) -> None:
        (self.root / "skills" / "lifecycle" / "references" / "new.md").write_text("# New\n", encoding="utf-8")
        self.assert_refused("skills/lifecycle/references/new.md")

    def test_a_version_bump_keeps_the_evidence(self) -> None:
        manifest = self.root / ".codex-plugin" / "plugin.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["version"] = "99.0.0"
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.append("CHANGELOG.md")
        self.append("README.md")
        self.commit_all(self.root, "release 99.0.0")
        code, output = self.validate("--require-current-evidence")
        self.assertEqual(code, 0, output)

    def test_a_commit_that_cannot_be_checked_is_refused(self) -> None:
        for commit, expected in (
            ("a" * 40, "does not have"),
            (self.code[:12], "one clean commit"),
            (self.code + "-dirty", "one clean commit"),
        ):
            with self.subTest(commit=commit):
                self.record(self.root, commit)
                self.assert_refused(commit, expected)

    def test_a_commit_outside_the_released_history_is_refused(self) -> None:
        git(self.root, "checkout", "-b", "side", self.code)
        git(self.root, "commit", "--allow-empty", "-m", "side")
        side = git(self.root, "rev-parse", "HEAD").stdout.strip()
        git(self.root, "checkout", "main")
        self.record(self.root, side)
        self.assert_refused(side, "not part of the history of HEAD")

    def test_a_shallow_clone_says_how_to_get_the_history(self) -> None:
        clone = self.base / "clone"
        git(self.base, "clone", "--depth", "1", self.root.as_uri(), str(clone))
        self.assert_refused(self.code, "git fetch --unshallow", root=clone)
        git(clone, "fetch", "--unshallow")
        code, output = self.validate("--require-current-evidence", root=clone)
        self.assertEqual(code, 0, output)

    def test_an_ordinary_validation_ignores_stale_evidence(self) -> None:
        self.append(RUNNER, "\n")
        self.commit_all(self.root, "change")
        code, output = self.validate()
        self.assertEqual(code, 0, output)

    def test_every_listed_input_names_a_real_file(self) -> None:
        # A pattern left behind by a rename would make the comparison pass on nothing.
        for pattern in load_eval_runner().EVIDENCE_INPUTS:
            with self.subTest(pattern=pattern):
                self.assertTrue(list(ROOT.glob(pattern)))


if __name__ == "__main__":
    unittest.main()
