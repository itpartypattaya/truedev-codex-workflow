"""Hook input is UTF-8 JSON from Codex, whatever the console code page is.

Requirement: a hook payload with non-ASCII text (a Cyrillic command or folder
name) must be read as UTF-8 and handled like any other payload. On Windows the
default stdin encoding is the ANSI code page (cp1251 for Russian), so reading
stdin as text turned UTF-8 bytes into lone surrogates and every hook call that
carried Cyrillic failed with "hook failed safely: UnicodeEncodeError".
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "truedev_workflow.py"


class HookStdinEncodingTest(unittest.TestCase):
    def run_hook(self, event: str, payload: dict, *, cwd: Path | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        # Reproduce a Windows console with a Russian ANSI code page on any OS.
        env["PYTHONIOENCODING"] = "cp1251:surrogateescape"
        env.pop("PYTHONUTF8", None)
        env["PLUGIN_ROOT"] = str(ROOT)
        return subprocess.run(
            [sys.executable, str(SCRIPT), "hook", event],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            cwd=cwd,
            env=env,
            timeout=60,
        )

    def test_pre_tool_with_cyrillic_command_is_not_a_hook_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="Курс-") as tmp:
            payload = {
                "hook_event_name": "PreToolUse",
                "session_id": "encoding-test",
                "cwd": tmp,
                "tool_name": "Bash",
                # "И" is D0 98 in UTF-8; 0x98 is undefined in cp1251.
                "tool_input": {"command": "rg -n 'Курс по ИИ' MEMORY.md"},
            }
            result = self.run_hook("pre-tool", payload)
        stderr = result.stderr.decode("utf-8", errors="replace")
        self.assertNotIn("hook failed safely", stderr)
        self.assertEqual(result.returncode, 0, stderr)

    def test_pre_tool_finds_an_open_gate_at_the_utf8_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as outer:
            root = Path(outer) / "\u041a\u0443\u0440\u0441"
            root.mkdir()
            (root / ".gitignore").write_text(".truedev-workflow/\n", encoding="utf-8")
            for args in (
                ("init", "-b", "main"),
                ("add", ".gitignore"),
                ("-c", "user.email=test@example.invalid", "-c", "user.name=TrueDev Test", "commit", "-m", "fixture"),
            ):
                subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
            for args in (
                ("start", "--task", "fixture", "--base", "main"),
                ("finish", "--step", "CONTEXT_CHECK"),
                ("gate", "--step", "SCOPE"),
            ):
                setup = subprocess.run(
                    [sys.executable, str(SCRIPT), "lifecycle", *args], cwd=root, capture_output=True, timeout=30
                )
                self.assertEqual(setup.returncode, 0, setup.stderr.decode("utf-8"))

            result = self.run_hook("pre-tool", {
                "hook_event_name": "PreToolUse",
                "session_id": "encoding-test",
                "cwd": str(root),
                "tool_name": "apply_patch",
                "tool_input": {"patch": "example patch"},
            }, cwd=Path(outer))

        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
        self.assertTrue(result.stdout, "The hook did not find the open gate in the UTF-8 path")
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("SCOPE", decision["permissionDecisionReason"])

    def test_stop_with_cyrillic_message_is_not_a_hook_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="Курс-") as tmp:
            payload = {
                "hook_event_name": "Stop",
                "session_id": "encoding-test",
                "cwd": tmp,
                "last_assistant_message": "Готово: разбор урока про ИИ лежит в отчёте.",
            }
            result = self.run_hook("stop", payload)
        stderr = result.stderr.decode("utf-8", errors="replace")
        self.assertNotIn("hook failed safely", stderr)
        self.assertEqual(result.returncode, 0, stderr)


if __name__ == "__main__":
    unittest.main()
