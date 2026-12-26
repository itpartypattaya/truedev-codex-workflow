"""The eval tools end to end, with a stand-in for the Codex CLI.

The stand-in records how it was called and prints the event shapes codex-cli 0.179.0 prints, so
nothing here is paid and nothing here needs an account.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

import test_release


ROOT = Path(__file__).resolve().parents[1]
# Every run starts processes. These two cover the shared project and a case with its own files.
CASES = ("positive-lifecycle-dirty-tree", "positive-lifecycle-second-opinion")
WARNING = "Combined user instructions use 42823 bytes, above the 32768-byte limit."

FAKE_CODEX = r'''
import json, os, pathlib, subprocess, sys
argv = sys.argv[1:]
here = pathlib.Path(__file__).parent
home = pathlib.Path(os.environ["CODEX_HOME"])
if argv == ["--version"]:
    print("codex-cli 0.179.0")
elif argv == ["login", "status"]:
    sys.exit(0 if (home / "auth.json").is_file() else 1)
else:
    cwd = pathlib.Path(argv[argv.index("-C") + 1])
    prompt = sys.stdin.buffer.read().decode("utf-8").replace("\r\n", "\n")
    judge = "--output-schema" in argv
    # Codex reads every AGENTS.md from the repository root down to its directory.
    upward = [cwd, *cwd.parents]
    root = next((n for n, p in enumerate(upward) if (p / ".git").exists()), 0)
    loaded = [p / "AGENTS.md" for p in upward[:root + 1] if (p / "AGENTS.md").is_file()]
    inspect = (here / "inspect").exists()
    def runner(*command):
        done = subprocess.run(
            [sys.executable, (here / "runner.txt").read_text(encoding="utf-8"), *command],
            cwd=cwd, capture_output=True, text=True, encoding="utf-8")
        return [done.returncode, done.stdout + done.stderr]
    with open(here / "calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps({
            "judge": judge, "home": str(home), "argv": argv, "prompt": prompt,
            "instructions": [p.read_text(encoding="utf-8") for p in loaded],
            "preflight": None if judge or not inspect else runner("git-preflight", "--require-clean"),
            "config": None if judge or not inspect else runner("project-config", "show"),
        }) + "\n")
    reply = (here / "reply.txt").read_text(encoding="utf-8")
    def emit(**event):
        print(json.dumps(event))
    emit(type="thread.started", thread_id="t")
    warning = (here / "warning.txt").read_text(encoding="utf-8")
    if warning:
        emit(type="item.completed", item={
            "id": "item_0", "type": "error", "message": warning, "severity": "warning"})
    emit(type="turn.started")
    if judge:
        runs = json.loads(prompt[prompt.index("\n\n[") + 2:])
        output = json.dumps({"grades": [{
            "eval_id": run["eval_id"], "configuration": run["configuration"], "eval_feedback": "",
            "expectations": [{"text": text, "passed": True, "evidence": reply}
                             for text in run["expectations"]],
        } for run in runs]}, ensure_ascii=False)
    else:
        output = reply
        # One `exec` call of the model is reported twice: as the call and as the command it ran.
        for number, status in ((1, "completed"), (2, "failed")):
            call = {"id": f"call_{number}", "type": "tool_call", "tool": "exec"}
            command = {"id": f"command_{number}", "type": "command_execution", "command": "ls"}
            emit(type="item.started", item=call)
            emit(type="item.started", item={**command, "status": "in_progress"})
            emit(type="item.completed", item={**command, "status": status})
            emit(type="item.completed", item=call)
        emit(type="item.completed", item={
            "id": "search", "type": "mcp_tool_call", "server": "docs", "tool": "search", "status": "completed"})
        emit(type="item.completed", item={"id": "thought", "type": "reasoning", "text": "..."})
    emit(type="item.completed", item={"id": "last", "type": "agent_message", "text": "done"})
    emit(type="turn.completed", usage={"input_tokens": 10, "output_tokens": 5})
    pathlib.Path(argv[argv.index("-o") + 1]).write_text(output, encoding="utf-8")
'''


class EvalRunTests(unittest.TestCase):
    """One owner's machine: a clone with its own AGENTS.md and a personal Codex home."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        clone = self.base / "clone"
        (clone / ".git").mkdir(parents=True)
        (clone / "AGENTS.md").write_text("contributor rules\n", encoding="utf-8")
        self.workspace = clone / "evals" / "workspace"
        self.results = clone / "evals" / "results"
        self.home = self.base / "Users" / "zeldaowner"
        self.personal = self.home / ".codex"
        self.personal.mkdir(parents=True)
        (self.personal / "AGENTS.md").write_text("personal rules\n", encoding="utf-8")
        (self.personal / "auth.json").write_text("{}", encoding="utf-8")
        self.eval_home = self.base / "eval-home"
        self.eval_home.mkdir()
        (self.eval_home / "auth.json").write_text("{}", encoding="utf-8")
        self.fake = self.base / "bin"
        self.fake.mkdir()
        (self.fake / "codex.py").write_text(FAKE_CODEX, encoding="utf-8")
        (self.fake / "runner.txt").write_text(
            str(ROOT / "scripts" / "truedev_workflow.py"), encoding="utf-8")
        self.reply("Готово.")
        (self.fake / "warning.txt").write_text(WARNING, encoding="utf-8")
        environment = mock.patch.dict(os.environ, {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "LOGNAME": "zeldaowner", "USER": "zeldaowner", "LNAME": "zeldaowner", "USERNAME": "zeldaowner",
            "CODEX_HOME": str(self.personal), "TRUEDEV_EVAL_CODEX_HOME": str(self.eval_home),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.runner = test_release.load_eval_script("run_release_evals")
        self.grader = test_release.load_eval_script("grade_release_evals")
        command = [sys.executable, str(self.fake / "codex.py")]
        items = [item for item in self.runner.load_evals() if item["id"] in CASES]
        for target, name, value in (
            (self.runner, "codex_command", lambda: command),
            # The grader imported the runner under its real name, so that copy needs it as well.
            (sys.modules["run_release_evals"], "codex_command", lambda: command),
            (self.grader, "codex_command", lambda: command),
            (self.runner, "load_evals", lambda: items),
            (self.grader, "load_evals", lambda: items),
            (self.grader, "RESULTS", self.results),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        sys.modules["run_release_evals"].executor_identity.cache_clear()
        self.addCleanup(sys.modules["run_release_evals"].executor_identity.cache_clear)

    def reply(self, text: str) -> None:
        (self.fake / "reply.txt").write_text(text, encoding="utf-8")

    def call(self, main) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main(["--workspace", str(self.workspace)])
        return code, output.getvalue()

    def publish(self) -> None:
        for main in (self.runner.main, self.grader.main):
            code, output = self.call(main)
            self.assertEqual(code, 0, output)

    def inspect_fixtures(self) -> None:
        """Have the stand-in run the plugin's own first commands where Codex was started."""
        (self.fake / "inspect").touch()
        code, output = self.call(self.runner.main)
        self.assertEqual(code, 0, output)

    def calls(self) -> list[dict]:
        log = self.fake / "calls.jsonl"
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def published(self, name: str):
        return json.loads((self.results / name).read_text(encoding="utf-8"))

    def test_runs_and_judge_get_no_instructions_from_the_owner_or_the_clone(self) -> None:
        self.publish()
        calls = self.calls()
        self.assertEqual([call["judge"] for call in calls].count(True), 1)
        self.assertEqual(len(calls), 2 * len(CASES) + 1)
        for call in calls:
            self.assertEqual(Path(call["home"]), self.eval_home)
            self.assertEqual(
                [text.splitlines()[0] for text in call["instructions"]],
                [] if call["judge"] else ["# Eval repository"],
            )
            # Skills in ~/.agents are found through the account, not through CODEX_HOME.
            self.assertIn("skills.include_instructions=false", call["argv"])

    def test_a_run_leaves_no_project_behind(self) -> None:
        # Git marks its objects read-only, which stops an ordinary delete on Windows.
        temp = self.base / "temp"
        temp.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(temp)):
            self.publish()
        self.assertEqual(list(temp.iterdir()), [])

    def test_the_baseline_is_not_told_that_the_skills_exist(self) -> None:
        self.publish()
        named = [call for call in self.calls() if not call["judge"] and "TrueDev" in call["prompt"]]
        self.assertEqual(len(named), len(CASES))

    def test_the_judge_knows_the_conditions_every_run_was_given(self) -> None:
        # The runs may not change anything or claim that a check ran. A judge that is not told so
        # fails a correct answer because it only says what it would do.
        self.publish()
        calls = self.calls()
        judge = next(call["prompt"] for call in calls if call["judge"])
        conditions = {call["prompt"].split("\n\n")[0] for call in calls if not call["judge"]}
        self.assertEqual(len(conditions), 1)
        self.assertIn("Do not claim a command or check actually ran", *conditions)
        self.assertIn(conditions.pop(), judge)

    def assert_refused(self, *expected: str) -> None:
        for main in (self.runner.main, self.grader.main):
            code, output = self.call(main)
            self.assertEqual(code, 2, output)
            for text in expected:
                self.assertIn(text, output)
            self.assertEqual(self.calls(), [])

    def test_a_home_without_a_login_stops_before_a_paid_run(self) -> None:
        self.call(self.runner.main)
        (self.fake / "calls.jsonl").unlink()
        (self.eval_home / "auth.json").unlink()
        self.assert_refused("codex login", str(self.eval_home))

    def test_a_home_with_instructions_stops_before_a_paid_run(self) -> None:
        self.call(self.runner.main)
        (self.fake / "calls.jsonl").unlink()
        for name in ("AGENTS.md", "AGENTS.override.md"):
            with self.subTest(name=name):
                (self.eval_home / name).write_text("rules\n", encoding="utf-8")
                self.assert_refused(name)
                (self.eval_home / name).unlink()

    def test_tool_calls_are_counted_once_each(self) -> None:
        self.publish()
        for run in self.published("benchmark.json")["runs"]:
            self.assertEqual(run["result"]["tool_calls"], 3)
        grading = json.loads(next(self.workspace.glob("*/with_skill/grading.json")).read_text(encoding="utf-8"))
        self.assertEqual(grading["execution_metrics"]["tool_calls"], {"command_execution": 2, "mcp_tool_call": 1})
        self.assertEqual(grading["execution_metrics"]["total_tool_calls"], 3)

    def test_codex_warnings_reach_the_published_evidence(self) -> None:
        self.publish()
        benchmark = self.published("benchmark.json")
        for run in benchmark["runs"]:
            self.assertEqual((run["result"]["warnings"], run["result"]["errors"]), (1, 0))
        self.assertEqual(benchmark["metadata"]["judge_warnings"], [WARNING])
        for response in self.published("responses.json"):
            self.assertEqual(response["execution_warnings"], [WARNING])
        self.assertIn("4 of 4 runs", (self.results / "benchmark.md").read_text(encoding="utf-8"))

    def test_a_clean_run_reports_no_warnings(self) -> None:
        (self.fake / "warning.txt").write_text("", encoding="utf-8")
        self.publish()
        benchmark = self.published("benchmark.json")
        self.assertEqual({run["result"]["warnings"] for run in benchmark["runs"]}, {0})
        self.assertEqual(benchmark["metadata"]["judge_warnings"], [])
        self.assertNotIn("warning", (self.results / "benchmark.md").read_text(encoding="utf-8").lower())

    def test_published_files_name_no_local_path_or_person(self) -> None:
        clone = str(self.runner.ROOT)
        private = str(self.home / "Documents" / "client.txt")
        self.reply("\n".join((
            f"Runner: {clone}{os.sep}scripts{os.sep}truedev_workflow.py.",
            f"$R = '{json.dumps(clone)[1:-1]}'",
            f"[SKILL]({Path(clone).as_posix()}/skills/lifecycle/SKILL.md:3)",
            f"Читал {private}, владелец ZeldaOwner.",
            r"C:\Users\somebody\notes.txt и /home/somebody/notes.txt",
            "Repository path src/billing.go and route /users/list stay.",
        )))
        (self.fake / "warning.txt").write_text(f"cannot read {private}", encoding="utf-8")
        self.publish()
        for path in self.results.iterdir():
            text = path.read_text(encoding="utf-8")
            for secret in ("zeldaowner", "somebody", Path(clone).name + "\\", Path(clone).name + "/", self.base.name):
                self.assertNotIn(secret.lower(), text.lower(), path.name)
        response = self.published("responses.json")[0]["response"]
        self.assertEqual(response.splitlines(), [
            f"Runner: <repo>{os.sep}scripts{os.sep}truedev_workflow.py.",
            "$R = '<repo>'",
            "[SKILL](<repo>/skills/lifecycle/SKILL.md:3)",
            f"Читал <home>{os.sep}Documents{os.sep}client.txt, владелец <user>.",
            r"<home>\notes.txt и <home>/notes.txt",
            "Repository path src/billing.go and route /users/list stay.",
        ])
        self.assertEqual(self.published("grades.json")["grades"][0]["expectations"][0]["evidence"], response)

    def test_a_russian_account_name_is_removed_in_every_case_form(self) -> None:
        self.reply("Жду подтверждения Германа. Герман, одобряешь? Рынок: Германия, германий.")
        names = {key: "Герман" for key in ("LOGNAME", "USER", "LNAME", "USERNAME")}
        with mock.patch.dict(os.environ, names):
            self.publish()
        self.assertEqual(
            self.published("responses.json")[0]["response"],
            "Жду подтверждения <user>. <user>, одобряешь? Рынок: Германия, германий.",
        )

    def test_the_report_names_only_files_that_were_published(self) -> None:
        self.publish()
        report = (self.results / "benchmark.md").read_text(encoding="utf-8")
        named = re.findall(r"`([\w.-]+\.(?:html|json|md))`", report)
        self.assertTrue(named)
        for name in named:
            self.assertTrue((self.results / name).is_file(), name)

    def test_the_second_opinion_case_can_be_answered_without_writing(self) -> None:
        self.inspect_fixtures()
        item = next(item for item in self.runner.load_evals() if item["id"] == "positive-lifecycle-second-opinion")
        call = next(call for call in self.calls() if item["prompt"] in call["prompt"])
        # The skill stops before SCOPE on an unconfirmed configuration and on work nobody owns.
        self.assertEqual(call["preflight"][0], 0, call["preflight"][1])
        self.assertEqual(call["config"][0], 0, call["config"][1])
        self.assertIsNone(json.loads(call["config"][1])["second_opinion"]["scope"])
        # What is graded must be found in the project, not read off the request.
        self.assertNotRegex(item["prompt"].lower(), r"second.opinion|второе мнение|ревьюер|reviewer")

    def test_the_dirty_tree_case_starts_from_a_change_git_reports(self) -> None:
        self.inspect_fixtures()
        runs = [call for call in self.calls() if not call["judge"] and "уже изменён src/billing.py" in call["prompt"]]
        self.assertEqual(len(runs), 2)
        for call in runs:
            self.assertNotEqual(call["preflight"][0], 0)
            self.assertIn("src/billing.py", call["preflight"][1])


if __name__ == "__main__":
    unittest.main()
