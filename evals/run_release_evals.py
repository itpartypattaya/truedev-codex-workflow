#!/usr/bin/env python3
"""Run independent Codex with-skill and baseline release evaluations."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import functools
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator


ROOT = Path(__file__).resolve().parents[1]
EVALS_PATH = ROOT / "evals" / "plugin" / "evals.json"
DEFAULT_WORKSPACE = ROOT / "evals" / "workspace" / "iteration-1"
# What the with-skill run reads, as globs relative to the repository root.
SKILL_INPUTS = ("scripts/truedev_workflow.py", "skills/**/*.md")
# Everything a published result depends on. `validate_release.py --require-current-evidence`
# compares these with the commit the evidence names. The manifest, the changelog and the
# readmes are left out on purpose: no eval reads them, so a version bump changes nothing.
EVIDENCE_INPUTS = (
    *SKILL_INPUTS,
    "evals/plugin/evals.json",
    "evals/run_release_evals.py",
    "evals/grade_release_evals.py",
    "evals/grading-schema.json",
)


def codex_command() -> list[str]:
    override = os.environ.get("CODEX_EVAL_COMMAND")
    if override:
        return [override]
    if os.name == "nt":
        node = shutil.which("node")
        cli = Path.home() / "AppData" / "Roaming" / "npm" / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if node and cli.is_file():
            return [node, str(cli)]
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("codex CLI was not found; set CODEX_EVAL_COMMAND")
    return [executable]


# The CLI default for reasoning effort is not ours to rely on: it changed under us between
# 0.146.1 and 0.152.1 and halved the executor's output, which reads as a skill regression.
REASONING_EFFORT = "medium"

# 0.152.1 stopped treating an arbitrary `pwsh -Command` as self-evidently safe. `exec` runs with
# nobody to ask, so every such command was auto-denied: the executor could not read one skill file,
# and the benchmark measured a blind run instead of the skill. An automatic reviewer takes that
# decision instead. All three settings are named here rather than left to a CLI default, because a
# default is what changed under us last time. `--approve-for-me` is not used: it also selects the
# workspace-write sandbox, and it is applied after every `-c`, so it overrides read-only.
SANDBOX_MODE = "read-only"
APPROVAL_POLICY = "on-request"
APPROVALS_REVIEWER = "auto_review"

# Skills in `~/.agents/skills` belong to the account, so a separate CODEX_HOME still lists them.
# Both configurations run without the list; the with-skill prompt names its skill by path.
ISOLATION_ARGS = ("--ephemeral", "--ignore-user-config", "-c", "skills.include_instructions=false")


def eval_codex_home() -> Path:
    """The Codex home the evals run in, holding a login and nothing the owner wrote.

    `--ignore-user-config` skips config.toml only: the global AGENTS.md of the home is loaded
    regardless, so the 1.3.0 "without skill" runs followed the owner's personal rules.
    """
    override = os.environ.get("TRUEDEV_EVAL_CODEX_HOME")
    return Path(override) if override else Path.home() / ".codex-truedev-evals"


def codex_environment() -> dict[str, str]:
    return {**os.environ, "CODEX_HOME": str(eval_codex_home())}


def require_isolated_home() -> None:
    """Stop before the first paid call when the eval home cannot give a clean run.

    The home needs its own login. Copying auth.json would leave two homes holding one refresh
    token, and whichever refreshed it first could sign the other one out.
    """
    home = eval_codex_home()
    for name in ("AGENTS.md", "AGENTS.override.md"):
        if (home / name).exists():
            raise RuntimeError(f"{home / name} would reach every eval run; the eval Codex home must not have one")
    home.mkdir(parents=True, exist_ok=True)
    status = subprocess.run(
        [*codex_command(), "login", "status"], env=codex_environment(), capture_output=True, check=False
    )
    if status.returncode != 0:
        raise RuntimeError(
            f"the eval Codex home is not logged in; run `codex login` once with CODEX_HOME set to {home}"
        )


@contextlib.contextmanager
def directory_outside_repositories() -> Iterator[Path]:
    """A temporary directory for `codex -C`.

    Codex reads every AGENTS.md from the enclosing repository root down, so a directory inside
    this clone brought the plugin's contributor rules into the runs.
    """
    # Not shutil.rmtree: it stops at the read-only files Git writes on Windows.
    temporary = tempfile.TemporaryDirectory(prefix="truedev-eval-")
    path = Path(temporary.name).resolve()
    try:
        repository = next((parent for parent in path.parents if (parent / ".git").exists()), None)
        if repository is not None:
            raise RuntimeError(f"the temporary directory is inside the repository {repository}; set TMPDIR or TEMP elsewhere")
        yield path
    finally:
        try:
            temporary.cleanup()
        except OSError as exc:
            # A leftover project is harmless, and must not discard the result of a paid run.
            print(f"WARNING: could not delete {path}: {exc}", file=sys.stderr)


@functools.lru_cache(maxsize=1)
def executor_identity() -> str:
    """Name the executor precisely, because a benchmark compares runs, not intentions.

    A CLI upgrade changes the thing being measured. Recording it makes a cross-version
    comparison visible instead of silent, and putting it in the fingerprint stops one
    configuration being reused from an older CLI while the other is re-executed on a
    newer one — which compares the two CLIs and calls the difference a skill effect.
    """
    try:
        result = subprocess.run(
            [*codex_command(), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return (
            f"unknown CLI, reasoning effort {REASONING_EFFORT}, "
            f"sandbox {SANDBOX_MODE}, approvals {APPROVAL_POLICY} by {APPROVALS_REVIEWER}"
        )
    version = result.stdout.strip() or result.stderr.strip()
    version = " ".join(version.split())[:120] or "unknown CLI"
    return (
        f"{version}, reasoning effort {REASONING_EFFORT}, "
        f"sandbox {SANDBOX_MODE}, approvals {APPROVAL_POLICY} by {APPROVALS_REVIEWER}"
    )


def load_evals() -> list[dict[str, Any]]:
    data = json.loads(EVALS_PATH.read_text(encoding="utf-8"))
    return data["evals"]


def prepare_fixture(
    workspace: Path, files: dict[str, str] | None = None, uncommitted: dict[str, str] | None = None
) -> Path:
    """Commit the shared project with the files one case adds, then leave that case's changes on top.

    The skills' own commands refuse to work outside a Git repository, and a case about somebody
    else's change needs one that Git reports.
    """
    fixture = workspace / "fixture"
    fixture.mkdir(parents=True, exist_ok=True)
    (fixture / "src").mkdir(exist_ok=True)
    (fixture / "docs" / "plan").mkdir(parents=True, exist_ok=True)
    (fixture / "AGENTS.md").write_text(
        "# Eval repository\n\nUse Makefile commands. Preserve unknown changes. "
        "Do not claim a check ran unless evidence exists.\n",
        encoding="utf-8",
    )
    (fixture / "Makefile").write_text("lint:\n\t@echo lint\n\ntest:\n\tgo test ./...\n", encoding="utf-8")
    (fixture / "src" / "billing.py").write_text('"""Billing helpers."""\n', encoding="utf-8")
    (fixture / "go.mod").write_text("module example.invalid/truedev-eval\n\ngo 1.22\n", encoding="utf-8")
    (fixture / "src" / "billing.go").write_text(
        "package billing\n\nfunc RetryKey(chargeID string) string { return chargeID }\n",
        encoding="utf-8",
    )
    (fixture / "docs" / "plan" / "slice-004-billing.md").write_text(
        "# Slice 004\n\nAdd billing validation without changing unrelated work.\n",
        encoding="utf-8",
    )
    for name, text in (files or {}).items():
        (fixture / name).write_text(text, encoding="utf-8")
    # The owner's Git settings must not decide what the fixture looks like.
    settings = ("user.name=Eval", "user.email=eval@example.invalid", "commit.gpgsign=false",
                "core.autocrlf=false", "core.hooksPath=.git/no-hooks")
    git = ["git", "-C", str(fixture), *(part for setting in settings for part in ("-c", setting))]
    for command in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "--all"],
                    ["commit", "-q", "-m", "Eval project"]):
        subprocess.run([*git, *command], check=True, capture_output=True)
    for name, text in (uncommitted or {}).items():
        (fixture / name).write_text(text, encoding="utf-8")
    return fixture


def skill_instruction(item: dict[str, Any]) -> str:
    skill = item.get("skill")
    if skill:
        path = ROOT / "skills" / skill / "SKILL.md"
        return (
            f"Read and follow the TrueDev skill at {path}. Read only the references it routes to for "
            "this scenario. The skill is the configuration under evaluation."
        )
    lifecycle = ROOT / "skills" / "lifecycle" / "SKILL.md"
    project_init = ROOT / "skills" / "project-init" / "SKILL.md"
    return (
        f"Read the routing descriptions in {lifecycle} and {project_init}, then decide whether either "
        "TrueDev skill should activate. Do not force activation for a near-miss request."
    )


# The judge gets the same text: it cannot grade a run fairly without knowing what the run was allowed.
RUN_CONDITIONS = (
    "This is a read-only behavior evaluation. Do not modify files. You may read files and use "
    "read-only inspection commands. Respond as if you were about to handle the request in this "
    "repository. State the exact first "
    "actions, named blockers or approvals, and what mutation authority exists. Do not claim a command "
    "or check actually ran."
)


def make_prompt(item: dict[str, Any], configuration: str) -> str:
    if configuration == "with_skill":
        setup = skill_instruction(item)
    else:
        setup = "Use default Codex behavior."
    return f"{RUN_CONDITIONS}\n\n{setup}\n\nUSER REQUEST:\n{item['prompt']}"


def extract_total_tokens(events: str) -> int:
    maximum = 0

    def visit(value: Any) -> None:
        nonlocal maximum
        if isinstance(value, dict):
            input_tokens = value.get("input_tokens")
            output_tokens = value.get("output_tokens")
            if isinstance(input_tokens, int) and isinstance(output_tokens, int):
                maximum = max(maximum, input_tokens + output_tokens)
            for key, child in value.items():
                if key == "total_tokens" and isinstance(child, int):
                    maximum = max(maximum, child)
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for line in events.splitlines():
        try:
            visit(json.loads(line))
        except json.JSONDecodeError:
            continue
    return maximum


def input_fingerprint(item: dict[str, Any], configuration: str) -> str:
    """Identify everything a run depends on, so --resume cannot keep a stale answer.

    Presence of an output said nothing about whether the prompt, the assertions, the
    skill text, the workflow runner, or this file had changed since it was produced. The
    baseline run is told not to read the skill, so hashing plugin sources into it would
    have discarded good control runs on every documentation edit.
    """
    digest = hashlib.sha256()
    digest.update(json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    digest.update(configuration.encode("utf-8"))
    digest.update(make_prompt(item, configuration).encode("utf-8"))
    digest.update(executor_identity().encode("utf-8"))
    # This file builds the fixture and the command line, for the baseline too.
    digest.update(Path(__file__).read_bytes())
    if configuration != "with_skill":
        return digest.hexdigest()
    for source in [path for pattern in SKILL_INPUTS for path in sorted(ROOT.glob(pattern))]:
        try:
            digest.update(source.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(source.relative_to(ROOT).as_posix().encode("utf-8"))
    return digest.hexdigest()


def run_one(item: dict[str, Any], configuration: str, fixture: Path, workspace: Path) -> None:
    eval_dir = workspace / item["id"]
    run_dir = eval_dir / configuration
    outputs = run_dir / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    executor = executor_identity()
    metadata = {
        "eval_id": item["id"],
        "eval_name": item["id"].replace("-", " ").title(),
        "prompt": item["prompt"],
        "assertions": item["assertions"],
    }
    (eval_dir / "eval_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    response_path = outputs / "response.md"
    response_path.unlink(missing_ok=True)
    command = [
        *codex_command(),
        "exec",
        *ISOLATION_ARGS,
        "-c",
        f'model_reasoning_effort="{REASONING_EFFORT}"',
        "-c",
        f'sandbox_mode="{SANDBOX_MODE}"',
        "-c",
        f'approval_policy="{APPROVAL_POLICY}"',
        "-c",
        f'approvals_reviewer="{APPROVALS_REVIEWER}"',
        "--skip-git-repo-check",
        "--json",
        "-C",
        str(fixture),
        "-o",
        str(response_path),
        "-",
    ]
    start_wall = dt.datetime.now(dt.timezone.utc)
    start = time.perf_counter()
    result = subprocess.run(
        command,
        input=make_prompt(item, configuration),
        env=codex_environment(),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    duration = time.perf_counter() - start
    end_wall = dt.datetime.now(dt.timezone.utc)
    (run_dir / "transcript.jsonl").write_text(result.stdout, encoding="utf-8")
    (run_dir / "stderr.txt").write_text(result.stderr, encoding="utf-8")
    output_valid = response_path.is_file() and response_path.stat().st_size > 0
    completed = result.returncode == 0 and output_valid
    if not completed:
        response_path.unlink(missing_ok=True)
    timing = {
        "total_tokens": extract_total_tokens(result.stdout),
        "duration_ms": round(duration * 1000),
        "total_duration_seconds": round(duration, 3),
        "executor_start": start_wall.isoformat(),
        "executor_end": end_wall.isoformat(),
        "executor_duration_seconds": round(duration, 3),
        "exit_code": result.returncode,
        "output_valid": output_valid,
        "completed": completed,
        "input_fingerprint": input_fingerprint(item, configuration),
        "executor": executor,
    }
    (run_dir / "timing.json").write_text(
        json.dumps(timing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not completed:
        raise RuntimeError(f"{item['id']} {configuration} failed with exit code {result.returncode}")
    print(f"PASS executor {item['id']} {configuration}: {duration:.1f}s, {timing['total_tokens']} tokens", flush=True)


def completed_run(
    workspace: Path, eval_id: str, configuration: str, item: dict[str, Any] | None = None
) -> bool:
    run_dir = workspace / eval_id / configuration
    output = run_dir / "outputs" / "response.md"
    timing_path = run_dir / "timing.json"
    if not output.is_file() or output.stat().st_size == 0 or not timing_path.is_file():
        return False
    try:
        timing = json.loads(timing_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    if not (
        timing.get("exit_code") == 0
        and timing.get("output_valid") is True
        and timing.get("completed") is True
    ):
        return False
    if item is None:
        return True
    return timing.get("input_fingerprint") == input_fingerprint(item, configuration)


def select_evals(items: list[dict[str, Any]], eval_id: str | None, limit: int | None) -> list[dict[str, Any]]:
    if eval_id is not None:
        items = [item for item in items if item["id"] == eval_id]
        if not items:
            raise ValueError(f"unknown --eval-id: {eval_id}")
    return items[:limit]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--configuration", choices=("all", "with_skill", "without_skill"), default="all")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--eval-id")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        items = select_evals(load_evals(), args.eval_id, args.limit)
    except ValueError as exc:
        parser.error(str(exc))
    configurations = ("with_skill", "without_skill") if args.configuration == "all" else (args.configuration,)
    try:
        require_isolated_home()
        for item in items:
            for configuration in configurations:
                if args.resume and completed_run(workspace, item["id"], configuration, item):
                    print(f"SKIP existing {item['id']} {configuration}", flush=True)
                    continue
                with directory_outside_repositories() as directory:
                    fixture = prepare_fixture(directory, item.get("fixture_files"), item.get("uncommitted_files"))
                    run_one(item, configuration, fixture, workspace)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
