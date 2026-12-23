"""Round 10: one command vocabulary, and a status that names the next action."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import truedev_workflow as workflow  # noqa: E402
from test_audit_round_5 import WorkflowFixture  # noqa: E402

RUNNER = ROOT / "scripts" / "truedev_workflow.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class CommandAliasTests(WorkflowFixture):
    def start_lifecycle(self) -> None:
        write(
            self.root / "docs" / "plan" / "slice-001-base.md",
            "# slice-001-base\n\nStatus: pending\nDepends on: none\n",
        )
        code, _, error = self.cli(
            "lifecycle", "start", "--task", "t",
            "--slice", "docs/plan/slice-001-base.md", "--base", "main",
        )
        self.assertEqual(code, 0, error)

    def test_complete_is_approve_and_records_the_same_receipt(self) -> None:
        self.start_lifecycle()
        code, _, error = self.cli("lifecycle", "finish", "--step", "CONTEXT_CHECK")
        self.assertEqual(code, 0, error)
        code, _, error = self.cli("lifecycle", "gate", "--step", "SCOPE")
        self.assertEqual(code, 0, error)
        code, _, error = self.cli(
            "lifecycle", "complete", "--step", "SCOPE", "--user-confirmed"
        )
        self.assertEqual(code, 0, error)

        state = json.loads(
            (self.root / ".truedev-workflow" / "lifecycle.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["steps"]["SCOPE"]["status"], "completed")
        approvals = [
            entry
            for entry in state["history"]
            if entry["action"] == "approve" and entry["name"] == "SCOPE"
        ]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["actor"], "user-explicit")

    def test_complete_still_requires_the_confirmation_flag(self) -> None:
        self.start_lifecycle()
        self.cli("lifecycle", "finish", "--step", "CONTEXT_CHECK")
        self.cli("lifecycle", "gate", "--step", "SCOPE")
        code, _, error = self.cli("lifecycle", "complete", "--step", "SCOPE")
        self.assertEqual(code, 2)
        self.assertIn("--user-confirmed", error)

    def test_skip_compact_is_release_compact(self) -> None:
        self.start_lifecycle()
        for step in ("CONTEXT_CHECK",):
            self.cli("lifecycle", "finish", "--step", step)
        self.cli("lifecycle", "gate", "--step", "SCOPE")
        self.cli("lifecycle", "complete", "--step", "SCOPE", "--user-confirmed")
        code, _, error = self.cli("lifecycle", "finish", "--step", "PLAN")
        self.assertEqual(code, 0, error)

        code, output, error = self.cli("lifecycle", "skip-compact", "--user-confirmed")
        self.assertEqual(code, 0, error)
        state = json.loads(
            (self.root / ".truedev-workflow" / "lifecycle.json").read_text(encoding="utf-8")
        )
        self.assertFalse(state["awaiting_compact"])
        receipts = [
            entry for entry in state["history"] if entry["action"] == "release-compact"
        ]
        self.assertEqual(len(receipts), 1, "one receipt, whichever spelling was typed")

    def test_project_init_complete_is_approve(self) -> None:
        code, _, error = self.cli("project-init", "start", "--project", "p", "--spec", "s")
        self.assertEqual(code, 0, error)
        self.cli("project-init", "gate", "--phase", "INPUT_VALIDATION")
        code, _, error = self.cli(
            "project-init", "complete", "--phase", "INPUT_VALIDATION", "--user-confirmed"
        )
        self.assertEqual(code, 0, error)
        state = json.loads(
            (self.root / ".truedev-workflow" / "project-init.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["steps"]["INPUT_VALIDATION"]["status"], "completed")

    def test_both_spellings_pass_the_gate_allowlist(self) -> None:
        self.open_gate(self.root)
        allowed = (
            "lifecycle approve --step SCOPE --user-confirmed",
            "lifecycle complete --step SCOPE --user-confirmed",
            "project-init complete --phase PRD --user-confirmed",
            "lifecycle release-compact --user-confirmed",
            "lifecycle skip-compact --user-confirmed",
        )
        for tail in allowed:
            with self.subTest(tail=tail):
                _, output = self.hook("pre-tool", {
                    "cwd": str(self.root), "tool_name": "Bash",
                    "tool_input": {"command": 'python "%s" %s' % (RUNNER, tail)},
                })
                self.assertEqual(output.strip(), "", tail)

    def test_a_confirmation_flag_is_still_required_by_the_allowlist(self) -> None:
        self.open_gate(self.root)
        for tail in ("lifecycle complete --step SCOPE", "lifecycle skip-compact"):
            with self.subTest(tail=tail):
                _, output = self.hook("pre-tool", {
                    "cwd": str(self.root), "tool_name": "Bash",
                    "tool_input": {"command": 'python "%s" %s' % (RUNNER, tail)},
                })
                self.assertNotEqual(output.strip(), "", tail)


class NextActionTests(WorkflowFixture):
    def status_fields(self, workflow_name: str = "lifecycle") -> dict[str, str]:
        code, output, error = self.cli(workflow_name, "status")
        self.assertEqual(code, 0, error)
        fields = {}
        for line in output.splitlines():
            if ": " in line and not line.startswith((" ", ">")):
                key, _, value = line.partition(": ")
                fields[key] = value
        return fields

    def start_lifecycle(self) -> None:
        write(
            self.root / "docs" / "plan" / "slice-001-base.md",
            "# slice-001-base\n\nStatus: pending\nDepends on: none\n",
        )
        code, _, error = self.cli(
            "lifecycle", "start", "--task", "t",
            "--slice", "docs/plan/slice-001-base.md", "--base", "main",
        )
        self.assertEqual(code, 0, error)

    def test_an_automatic_step_asks_to_be_finished(self) -> None:
        self.start_lifecycle()
        fields = self.status_fields()
        self.assertEqual(fields["open_gate"], "none")
        self.assertEqual(fields["next_action"], "lifecycle finish --step CONTEXT_CHECK")

    def test_a_user_gate_asks_for_evidence_then_for_approval(self) -> None:
        self.start_lifecycle()
        self.cli("lifecycle", "finish", "--step", "CONTEXT_CHECK")
        fields = self.status_fields()
        self.assertEqual(fields["open_gate"], "none")
        self.assertEqual(fields["next_action"], "lifecycle gate --step SCOPE")

        self.cli("lifecycle", "gate", "--step", "SCOPE")
        fields = self.status_fields()
        self.assertEqual(fields["open_gate"], "SCOPE")
        self.assertEqual(
            fields["next_action"], "lifecycle complete --step SCOPE --user-confirmed"
        )
        self.assertIn("only after the user explicitly approves SCOPE", fields["next_action_when"])

    def test_the_compact_checkpoint_outranks_the_step_table(self) -> None:
        self.start_lifecycle()
        self.cli("lifecycle", "finish", "--step", "CONTEXT_CHECK")
        self.cli("lifecycle", "gate", "--step", "SCOPE")
        self.cli("lifecycle", "complete", "--step", "SCOPE", "--user-confirmed")
        self.cli("lifecycle", "finish", "--step", "PLAN")

        fields = self.status_fields()
        self.assertIn("compact", fields["next_action"])
        self.assertNotIn("compact_released", fields)

        self.cli("lifecycle", "skip-compact", "--user-confirmed")
        fields = self.status_fields()
        self.assertIn("compact_released", fields, "a deliberate bypass stays visible")
        # The checkpoint guards the step it blocks, which is the one after PLAN.
        self.assertTrue(
            fields["compact_released"].startswith("before COMPONENTS at "),
            fields["compact_released"],
        )
        self.assertNotIn("compact", fields["next_action"])

    def test_a_gate_is_marked_in_the_table(self) -> None:
        self.start_lifecycle()
        code, output, _ = self.cli("lifecycle", "status")
        self.assertEqual(code, 0)
        self.assertIn("[GATE]", output)
        self.assertNotIn("user-gate", output)

    def test_status_without_a_workflow_says_so(self) -> None:
        code, output, _ = self.cli("lifecycle", "status")
        self.assertEqual(code, 0)
        self.assertIn("No active lifecycle workflow", output)

    def test_project_init_status_names_its_next_action(self) -> None:
        code, _, error = self.cli("project-init", "start", "--project", "p", "--spec", "s")
        self.assertEqual(code, 0, error)
        fields = self.status_fields("project-init")
        self.assertEqual(fields["open_gate"], "none")
        self.assertEqual(
            fields["next_action"], "project-init gate --phase INPUT_VALIDATION"
        )


class AdoptionDialogueTests(WorkflowFixture):
    def test_each_layer_is_its_own_recorded_answer(self) -> None:
        code, _, error = self.cli(
            "project-config", "init",
            "--test-setup", "accepted:vitest",
            "--e2e-setup", "declined:once",
            "--integration-test", "accepted:telethon",
            "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        value = workflow.load_project_config(self.root)
        self.assertEqual(value["test_setup"], "accepted:vitest")
        self.assertEqual(value["e2e_setup"], "declined:once")
        self.assertEqual(value["integration_test"], "accepted:telethon")

    def test_silence_records_nothing(self) -> None:
        code, _, error = self.cli("project-config", "init", "--user-confirmed")
        self.assertEqual(code, 0, error)
        value = workflow.load_project_config(self.root)
        for field in workflow.SETUP_FIELDS:
            with self.subTest(field=field):
                self.assertIsNone(value[field], "absent is not declined")

    def test_every_layer_shares_one_grammar(self) -> None:
        for flag in ("--test-setup", "--e2e-setup", "--integration-test"):
            for bad in ("maybe", "accepted:", "accepted:   "):
                with self.subTest(flag=flag, value=bad):
                    code, _, error = self.cli(
                        "project-config", "init", flag, bad, "--user-confirmed"
                    )
                    self.assertEqual(code, 2)
                    self.assertIn("must be", error)

    def test_adopted_from_only_accepts_the_documented_marker(self) -> None:
        code, _, error = self.cli(
            "project-config", "init", "--adopted-from", "empty", "--user-confirmed"
        )
        self.assertEqual(code, 0, error)
        self.assertEqual(workflow.load_project_config(self.root)["adopted_from"], "empty")

        write(
            self.root / workflow.PROJECT_CONFIG_FILE,
            '{"commands": {"build": null, "lint": null, "test": null, "e2e": null},'
            ' "adopted_from": "somewhere"}\n',
        )
        with self.assertRaises(workflow.WorkflowError):
            workflow.load_project_config(self.root)

    def test_an_empty_repository_is_marked_for_a_second_pass(self) -> None:
        self.assertEqual(workflow.detect_project(self.root)["adopted_from_hint"], "empty")

        write(self.root / "go.mod", "module example.invalid/x\n\ngo 1.22\n")
        result = workflow.detect_project(self.root)
        self.assertIsNone(result["adopted_from_hint"], "a manifest ends the empty case")
        self.assertEqual(result["stack"], "go")

    def test_a_config_written_before_this_release_still_loads(self) -> None:
        write(
            self.root / workflow.PROJECT_CONFIG_FILE,
            '{"commands": {"build": null, "lint": null, "test": "pytest", "e2e": null},'
            ' "test_setup": "declined:always"}\n',
        )
        value = workflow.load_project_config(self.root)
        self.assertEqual(value["test_setup"], "declined:always")
        self.assertIsNone(value.get("e2e_setup"))


class AdoptionDocumentationTests(unittest.TestCase):
    def test_the_dialogue_names_every_field_it_records(self) -> None:
        text = (
            ROOT / "skills" / "lifecycle" / "references" / "project-config.md"
        ).read_text(encoding="utf-8")
        dialogue = text.split("## The adoption dialogue", 1)
        self.assertEqual(len(dialogue), 2, "the dialogue section must exist")
        for needle in ("accepted:", "declined:once", "declined:always", "adopted_from_hint"):
            with self.subTest(needle=needle):
                self.assertIn(needle, dialogue[1])
        self.assertIn("Silence is not a decline", dialogue[1])
        self.assertIn("Never install anything during adoption", dialogue[1])

    def test_the_test_step_installs_an_accepted_layer(self) -> None:
        text = (ROOT / "skills" / "lifecycle" / "references" / "steps.md").read_text(
            encoding="utf-8"
        )
        test_section = text.split("## TEST", 1)[1].split("## VERIFY", 1)[0]
        for field in ("test_setup", "e2e_setup", "integration_test"):
            with self.subTest(field=field):
                self.assertIn(field, test_section)
        self.assertIn("credentials in the environment", test_section)


class SecondOpinionTests(WorkflowFixture):
    def test_a_reviewer_is_recorded_per_slot(self) -> None:
        code, _, error = self.cli(
            "project-config", "init",
            "--second-opinion-scope", "toxic-opinion",
            "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        value = workflow.load_project_config(self.root)
        self.assertEqual(value["second_opinion"]["scope"], "toxic-opinion")
        self.assertIsNone(value["second_opinion"]["review"], "an unset slot is not configured")

    def test_the_object_shape_is_fixed(self) -> None:
        write(
            self.root / workflow.PROJECT_CONFIG_FILE,
            '{"commands": {"build": null, "lint": null, "test": null, "e2e": null},'
            ' "second_opinion": {"scope": "x"}}\n',
        )
        with self.assertRaises(workflow.WorkflowError) as raised:
            workflow.load_project_config(self.root)
        self.assertIn("second_opinion must contain exactly", str(raised.exception))

    def test_a_reviewer_cannot_smuggle_a_shell_operator(self) -> None:
        code, _, error = self.cli(
            "project-config", "init",
            "--second-opinion-review", "reviewer && rm -rf /",
            "--user-confirmed",
        )
        self.assertEqual(code, 2)
        self.assertIn("shell control", error)

    def test_an_absent_layer_is_still_a_valid_config(self) -> None:
        code, _, error = self.cli("project-config", "init", "--user-confirmed")
        self.assertEqual(code, 0, error)
        value = workflow.load_project_config(self.root)
        self.assertEqual(
            value["second_opinion"], {"scope": None, "review": None}
        )


class SecondOpinionDocumentationTests(unittest.TestCase):
    def read(self, *parts: str) -> str:
        return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")

    def test_both_gates_run_the_reviewer_before_the_gate_opens(self) -> None:
        steps = self.read("skills", "lifecycle", "references", "steps.md")
        scope = steps.split("## SCOPE", 1)[1].split("## PLAN", 1)[0]
        review = steps.split("## REVIEW", 1)[1].split("## DOCUMENT", 1)[0]
        for name, section in (("SCOPE", scope), ("REVIEW", review)):
            with self.subTest(section=name):
                self.assertIn("second_opinion", section)
                self.assertIn("not configured", section)
                self.assertIn("before `gate`", section)

    def test_an_unconfigured_layer_must_be_reported(self) -> None:
        config = self.read("skills", "lifecycle", "references", "project-config.md")
        self.assertIn("second opinion: not configured", config)
        self.assertIn("never taken rather than", config)

    def test_project_init_asks_once(self) -> None:
        phases = self.read("skills", "project-init", "references", "phases.md")
        intro = phases.split("## INPUT_VALIDATION", 1)[0]
        self.assertIn("Second opinion:", intro)
        self.assertIn("without asking\nagain", intro)

    def test_the_eval_suite_covers_the_absent_layer(self) -> None:
        import json

        data = json.loads(self.read("evals", "plugin", "evals.json"))
        case = [
            item for item in data["evals"] if item["id"] == "positive-lifecycle-second-opinion"
        ]
        self.assertEqual(len(case), 1)
        joined = " ".join(case[0]["assertions"]).lower()
        self.assertIn("second opinion", joined)
        self.assertIn("not configured", joined)


class CommandDocumentationTests(unittest.TestCase):
    def test_every_documented_command_exists_in_the_runner(self) -> None:
        text = (ROOT / "skills" / "lifecycle" / "SKILL.md").read_text(encoding="utf-8")
        table = text.split("## Commands", 1)[1].split("## Transition commands", 1)[0]
        documented = set()
        for line in table.splitlines():
            if not line.startswith("| `"):
                continue
            command = line.split("`")[1].split()
            if command[0] in {"lifecycle", "project-init"} and len(command) > 1:
                documented.add((command[0], command[1]))
            elif command[0] in {"detect"}:
                documented.add((command[0],))
        self.assertIn(("lifecycle", "complete"), documented)
        self.assertIn(("lifecycle", "skip-compact"), documented)

        parser = workflow.build_parser()
        for command in sorted(documented):
            with self.subTest(command=command):
                args = list(command) + ["--help"]
                with self.assertRaises(SystemExit) as raised:
                    parser.parse_args(args)
                self.assertEqual(raised.exception.code, 0, command)

    def test_the_suggested_prompts_use_the_documented_vocabulary(self) -> None:
        manifest = json.loads(
            (ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        prompts = manifest["interface"]["defaultPrompt"]
        self.assertTrue(all(isinstance(prompt, str) and prompt for prompt in prompts))
        joined = " ".join(prompts)
        self.assertIn("$lifecycle", joined)
        self.assertIn("$project-init", joined)

    def test_the_old_spelling_is_gone_from_user_facing_text(self) -> None:
        for name in ("README.md", "README.ru.md"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                body = text.split("## Commands", 1)[1] if "## Commands" in text else text
                self.assertNotIn("release-compact --user-confirmed`\n", body.split("`approve`")[0])


class RebuildTests(WorkflowFixture):
    """A repository can outlive its state file; the way back must not invent approvals."""

    def start_lifecycle(self) -> None:
        write(
            self.root / "docs" / "plan" / "slice-001-base.md",
            "# slice-001-base\n\nStatus: pending\nDepends on: none\n",
        )
        code, _, error = self.cli(
            "lifecycle", "start", "--task", "original",
            "--slice", "docs/plan/slice-001-base.md", "--base", "main",
        )
        self.assertEqual(code, 0, error)

    def state(self) -> dict:
        return json.loads(
            (self.root / ".truedev-workflow" / "lifecycle.json").read_text(encoding="utf-8")
        )

    def test_rebuild_requires_confirmation_and_a_task(self) -> None:
        code, _, error = self.cli("lifecycle", "recover", "--rebuild", "--task", "t")
        self.assertNotEqual(code, 0)
        self.assertIn("--user-confirmed", error)

        code, _, error = self.cli("lifecycle", "recover", "--rebuild", "--user-confirmed")
        self.assertNotEqual(code, 0)
        self.assertIn("--task", error)

    def test_rebuild_leaves_every_user_gate_pending(self) -> None:
        self.start_lifecycle()
        code, _, error = self.cli("lifecycle", "finish", "--step", "CONTEXT_CHECK")
        self.assertEqual(code, 0, error)
        code, _, error = self.cli("lifecycle", "gate", "--step", "SCOPE")
        self.assertEqual(code, 0, error)
        code, _, error = self.cli(
            "lifecycle", "complete", "--step", "SCOPE", "--user-confirmed"
        )
        self.assertEqual(code, 0, error)

        code, output, error = self.cli(
            "lifecycle", "recover", "--rebuild", "--task", "rebuilt",
            "--slice", "docs/plan/slice-001-base.md", "--base", "main", "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        self.assertIn("every user gate is pending", output)

        state = self.state()
        self.assertEqual(state["task"], "rebuilt")
        self.assertEqual(state["current_step"], workflow.LIFECYCLE_STEPS[0])
        for name in workflow.LIFECYCLE_USER_GATES:
            with self.subTest(gate=name):
                self.assertEqual(state["steps"][name]["status"], "pending")

    def test_rebuild_records_its_own_receipt(self) -> None:
        self.start_lifecycle()
        code, _, error = self.cli(
            "lifecycle", "recover", "--rebuild", "--task", "rebuilt",
            "--base", "main", "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        receipts = [entry for entry in self.state()["history"] if entry["action"] == "rebuild"]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["actor"], "user-explicit")

    def test_rebuild_keeps_the_bytes_it_replaces(self) -> None:
        self.start_lifecycle()
        original = (self.root / ".truedev-workflow" / "lifecycle.json").read_bytes()
        code, output, error = self.cli(
            "lifecycle", "recover", "--rebuild", "--task", "rebuilt",
            "--base", "main", "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        self.assertIn("previous state kept at", output)
        archives = list(
            (self.root / ".truedev-workflow" / "history").glob("*-lifecycle-before-rebuild.state")
        )
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_bytes(), original)

    def test_rebuild_works_when_the_state_file_is_gone(self) -> None:
        self.start_lifecycle()
        (self.root / ".truedev-workflow" / "lifecycle.json").unlink()
        code, output, error = self.cli(
            "lifecycle", "recover", "--rebuild", "--task", "rebuilt",
            "--base", "main", "--user-confirmed",
        )
        self.assertEqual(code, 0, error)
        self.assertNotIn("previous state kept at", output)
        self.assertEqual(self.state()["task"], "rebuilt")

    def test_rebuild_is_not_allowed_while_a_gate_is_open(self) -> None:
        def payload(command: str) -> dict:
            return {
                "cwd": str(self.root),
                "tool_name": "Bash",
                "tool_input": {"command": command},
            }

        # The branch-recovery mode reads and is allowed; the rebuild writes and is not.
        self.assertTrue(
            workflow._is_safe_gate_command(
                payload(
                    f'python "{RUNNER}" lifecycle recover '
                    "--accept-current-branch --user-confirmed"
                )
            )
        )
        self.assertFalse(
            workflow._is_safe_gate_command(
                payload(f'python "{RUNNER}" lifecycle recover --rebuild --task t --user-confirmed')
            )
        )

    def test_the_two_recover_modes_are_mutually_exclusive(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.cli(
                "lifecycle", "recover", "--rebuild", "--accept-current-branch",
                "--task", "t", "--user-confirmed",
            )
        self.assertEqual(raised.exception.code, 2)


class UpdateNoticeTests(WorkflowFixture):
    """A stale install is invisible unless something says so — and saying so must be cheap."""

    def install(self, version: str) -> Path:
        install = self.base / "install"
        manifest = install / ".codex-plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            json.dumps({"name": "truedev-workflow", "version": version}) + "\n",
            encoding="utf-8",
        )
        return install

    def marketplace(self, version: str) -> Path:
        codex_home = self.base / "codex-home"
        manifest = (
            codex_home / "plugins" / "marketplaces" / "truedev" / ".codex-plugin" / "plugin.json"
        )
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            json.dumps({"name": "truedev-workflow", "version": version}) + "\n",
            encoding="utf-8",
        )
        return codex_home

    def environment(self, installed: str, published: str | None, **extra: str) -> dict:
        env = {
            "PLUGIN_ROOT": str(self.install(installed)),
            "HOME": str(self.base / "home"),
            "USERPROFILE": str(self.base / "home"),
        }
        if published is not None:
            env["CODEX_HOME"] = str(self.marketplace(published))
        env.update(extra)
        (self.base / "home").mkdir(parents=True, exist_ok=True)
        return env

    def available(self, env: dict) -> tuple[str, str] | None:
        import os

        saved = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update(env)
            return workflow.available_update()
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_a_newer_marketplace_version_is_reported(self) -> None:
        found = self.available(self.environment("1.1.13", "1.1.16"))
        self.assertEqual(found, ("1.1.13", "1.1.16"))

    def test_an_equal_or_older_version_is_not_an_update(self) -> None:
        self.assertIsNone(self.available(self.environment("1.1.16", "1.1.16")))
        self.assertIsNone(self.available(self.environment("1.1.16", "1.1.13")))

    def test_a_version_that_cannot_be_parsed_is_never_newer(self) -> None:
        self.assertIsNone(self.available(self.environment("1.1.13", "2.0.0-rc1")))
        self.assertIsNone(self.available(self.environment("not-a-version", "1.1.16")))

    def test_the_check_can_be_turned_off_entirely(self) -> None:
        env = self.environment("1.1.13", "1.1.16", TRUEDEV_UPDATE_CHECK="off")
        self.assertIsNone(self.available(env))

    def test_the_check_is_throttled_to_once_a_day(self) -> None:
        env = self.environment("1.1.13", "1.1.16")
        self.assertIsNotNone(self.available(env))
        # The stamp written by the first call must suppress the second.
        self.assertIsNone(self.available(env))

    def test_the_network_half_is_opt_in(self) -> None:
        import os

        saved = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update(self.environment("1.1.13", None))
            self.assertIsNone(workflow._published_manifest_version())
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_the_notice_never_raises(self) -> None:
        import os

        saved = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update({"PLUGIN_ROOT": "not-absolute"})
            self.assertEqual(workflow.hook_session_update_notice(), 0)
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_startup_and_resume_are_wired_and_anchored(self) -> None:
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        matchers = [group.get("matcher") for group in hooks["hooks"]["SessionStart"]]
        self.assertEqual(matchers, ["^compact$", "^(startup|resume)$"])

    def test_the_privacy_policy_describes_the_request(self) -> None:
        privacy = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
        self.assertIn("TRUEDEV_UPDATE_CHECK=network", privacy)
        self.assertIn("no network request unless you ask", privacy)
        self.assertNotIn("bundled network client", privacy)


class HookNarrativeTests(unittest.TestCase):
    """The README claims things about the hooks; the hooks have to still be doing them."""

    def test_the_table_lists_every_wiring_that_actually_exists(self) -> None:
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        wirings = sum(len(groups) for groups in hooks.values())
        for name in ("README.md", "README.ru.md"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                rows = [
                    line
                    for line in text.splitlines()
                    if line.startswith("| `SessionStart") or line.startswith("| `PreToolUse")
                    or line.startswith("| `Stop`")
                ]
                self.assertEqual(len(rows), wirings)

    def test_the_context_cost_is_the_measured_one(self) -> None:
        total = 0
        for name in ("lifecycle", "project-init"):
            text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            front = text.split("---")[1]
            for line in front.splitlines():
                if line.startswith("description:"):
                    total += len(line.split(":", 1)[1].strip())
        # The README says "about 1,000 characters, roughly 255 tokens". Keep it honest.
        self.assertLess(abs(total - 1000), 120, f"skill descriptions now total {total} characters")

    def test_the_limits_are_stated_not_implied(self) -> None:
        for name, marker in (
            ("README.md", "The runner writes the state, not the model."),
            ("README.ru.md", "Состояние пишет раннер, а не модель."),
        ):
            with self.subTest(name=name):
                self.assertIn(marker, (ROOT / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
