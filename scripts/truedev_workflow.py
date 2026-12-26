#!/usr/bin/env python3
"""Deterministic state and safety guard for the TrueDev Workflow plugin.

The script intentionally uses only the Python standard library. It is called both
by Codex hooks and by the bundled skills. Hooks are guardrails, not a security
boundary: Codex hosts may have tool paths that do not emit hook events. The runner
therefore also checks every gate at the one door no path can skip, its own
transitions: a gate records the working tree it was opened on, and approval refuses
evidence that has moved since. The directory edition ships without hooks and relies
on that check alone.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
from functools import wraps
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterable, Iterator, Mapping, Sequence


SCHEMA_VERSION = 4
MAX_STATE_BYTES = 1024 * 1024
MAX_HOOK_BYTES = 1024 * 1024
MAX_INSPECT_FILE_BYTES = 1024 * 1024
# Windows caps a command line near 32 KiB; stay far below it with room for the
# interpreter, the runner path, and the diff flags.
MAX_PATHSPEC_BYTES = 8000
LOCK_TIMEOUT_SECONDS = 5.0
INTEGRITY_PATH_LIMIT = 20
DETACHED_HEAD = "(detached)"
GIT_UNAVAILABLE = "(git-unavailable)"
BRANCH_SENTINELS = frozenset({DETACHED_HEAD, GIT_UNAVAILABLE})
STATE_DIR = ".truedev-workflow"
# Committed project description: how the repository builds, lints, and tests itself, and
# where its plan lives. Confirmed by the user once; read by every slice afterwards.
PROJECT_CONFIG_FILE = "truedev.project.json"
DEFAULT_PLAN_DIR = "docs/plan"
PROJECT_COMMANDS = ("build", "lint", "test", "e2e")
TEST_SETUP_VALUES = frozenset({"declined:once", "declined:always"})
SETUP_FIELDS = ("test_setup", "e2e_setup", "integration_test")
ADOPTED_FROM_VALUES = frozenset({"empty"})
# Where an outside reviewer is worth having: the scope before it is approved, and the diff
# before it is merged. Absent is a valid answer that the step has to state out loud.
SECOND_OPINION_SLOTS = ("scope", "review")
# An install stays on the version it was made with until someone updates it, so a stale
# install is invisible unless something says so. Checking costs nothing locally; reaching
# the network is a different promise, so that half is opt-in and off by default.
PLUGIN_NAME = "truedev-workflow"
UPDATE_CHECK_ENV = "TRUEDEV_UPDATE_CHECK"
UPDATE_MANIFEST_URL = (
    "https://raw.githubusercontent.com/itpartypattaya/truedev-codex-workflow/main/"
    ".codex-plugin/plugin.json"
)
UPDATE_CHECK_INTERVAL_SECONDS = 86400
UPDATE_COMMAND = (
    "codex plugin marketplace upgrade truedev-workflow, then reinstall the plugin and restart Codex"
)
SLICE_STATUSES = frozenset({"pending", "completed"})
LIFECYCLE_FILE = "lifecycle.json"
PROJECT_INIT_FILE = "project-init.json"

LIFECYCLE_STEPS = (
    "CONTEXT_CHECK",
    "SCOPE",
    "PLAN",
    "COMPONENTS",
    "IMPLEMENT",
    "TEST",
    "VERIFY",
    "REVIEW",
    "DOCUMENT",
    "CLOSE",
)
LIFECYCLE_USER_GATES = frozenset({"SCOPE", "COMPONENTS", "VERIFY", "REVIEW", "CLOSE"})

PROJECT_PHASES = (
    "INPUT_VALIDATION",
    "PRD",
    "ARCHITECTURE",
    "PLANNING",
    "DECOMPOSITION",
    "FINALIZE",
)
PROJECT_USER_GATES = frozenset(PROJECT_PHASES[:-1])
# Why an open gate goes back to work. Fixed words, because history holds no free text.
REVISE_REASONS = ("changes-requested", "check-failed", "evidence-changed")

VALID_STATUSES = frozenset({"pending", "in_progress", "awaiting_approval", "completed"})
# Line breaks are rejected with the other control characters: stored text is echoed
# into single-line status output that the model is told to trust. Unicode has three
# more of them: NEL, LINE SEPARATOR and PARAGRAPH SEPARATOR.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f\x85\u2028\u2029]")
HEX_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
SAFE_PATH_COMPONENT = re.compile(r"[A-Za-z0-9._-]+")
# A bare `&` chains commands in Command Prompt, so it belongs with the other
# separators; `&&` is covered by it.
SHELL_CONTROL = re.compile(r"(?:\r|\n|;|&|\|\||(?<!\|)\|(?!\|)|`|\$\(|[<>])")
# Values the allowlist passes through verbatim. PowerShell runs what stands in unquoted
# parentheses and ends a string at a typographic quote as well as at an ASCII one, so an
# unquoted value is limited to path and branch characters, and a quoted one holds nothing
# that closes or expands it early.
_VALUE = (
    r"(?:\"[^\"&|;<>`$\u201c-\u201e]*[^\"&|;<>`$\u201c-\u201e\\]\"|"
    r"'[^'&|;<>`$\u2018-\u201b]+'|"
    r"(?![-@~])[\w./\\:@~+-]+)"
)
_LIFECYCLE_STEP = r"--step\s+(?:" + "|".join(LIFECYCLE_STEPS) + r")"
_PROJECT_PHASE = r"--phase\s+(?:" + "|".join(PROJECT_PHASES) + r")"
_REVISE_REASON = r"--reason\s+(?:" + "|".join(REVISE_REASONS) + r")"
_RUNNER_CALL = (
    r"^\s*(?:python(?:3(?:\.\d+)?)?|py(?:\s+-3(?:\.\d+)?)?)\s+(?P<runner>" + _VALUE + r")\s+"
)
SAFE_RUNNER_COMMAND = re.compile(
    _RUNNER_CALL +
    r"(?:(?:lifecycle|project-init)\s+(?:status(?:\s+--all-changes)?|validate)|"
    r"project-init\s+validate-slices(?:\s+--plan-dir\s+" + _VALUE + r")?|"
    r"project-init\s+next-slice(?:\s+--plan-dir\s+" + _VALUE + r")?|"
    r"detect|project-config\s+show|"
    r"git-preflight(?:\s+(?:--require-clean|--expected-branch\s+" + _VALUE + r"))*|"
    r"inspect\s+(?:git-status|git-diff(?:\s+(?:--staged|--stat|--check|--name-only|--name-status))*|"
    r"file\s+--path\s+" + _VALUE + r")|"
    r"(?:lifecycle|project-init)\s+abandon\s+--user-confirmed|"
    r"lifecycle\s+recover\s+--accept-current-branch\s+--user-confirmed|"
    r"(?P<transition>lifecycle\s+(?:release-compact|skip-compact)\s+--user-confirmed|"
    r"(?:lifecycle\s+(?:approve|complete)\s+" + _LIFECYCLE_STEP
    + r"|project-init\s+(?:approve|complete)\s+" + _PROJECT_PHASE + r")"
    r"(?:\s+--accept-changes)?\s+--user-confirmed(?:\s+--accept-changes)?|"
    r"(?:lifecycle\s+revise\s+" + _LIFECYCLE_STEP
    + r"|project-init\s+revise\s+" + _PROJECT_PHASE + r")"
    r"(?:\s+" + _REVISE_REASON + r"\s+--user-confirmed|\s+--user-confirmed\s+" + _REVISE_REASON + r")))\s*$"
)
# Not read-only, so not part of the list above: it passes only when the lifecycle state
# is unreadable and there is no gate left in it to protect.
REBUILD_COMMAND = re.compile(
    _RUNNER_CALL + r"lifecycle\s+recover\s+--rebuild"
    r"(?:\s+(?:--(?:task|slice|base)\s+" + _VALUE + r"|--user-confirmed))+\s*$"
)
INVALID_STATE_EXITS = (
    "Once the user agrees, clear it with `lifecycle recover --rebuild --task \"<task>\" "
    "--user-confirmed` (every gate comes back pending) or `lifecycle abandon --user-confirmed`; "
    "for project-init, `project-init abandon --user-confirmed`. Both keep the original bytes."
)
# Hooks do not repeat the recorded name: it is text from the state file.
BRANCH_MISMATCH = (
    "the lifecycle started on branch <recorded>, not on the active one; `lifecycle status` names both. "
    "Switch back, or ask the user about `lifecycle recover --accept-current-branch --user-confirmed`"
)


class WorkflowError(RuntimeError):
    """A user-actionable workflow validation error."""


class BranchMismatchError(WorkflowError):
    """A valid lifecycle state is attached to a different Git branch."""


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    for name in ("GIT_EXTERNAL_DIFF", "GIT_PAGER", "PAGER"):
        env.pop(name, None)
    return env


def iter_tracked_paths(root: Path) -> Iterator[str]:
    """Stream tracked paths instead of buffering the whole index listing.

    A large monorepo produces tens of megabytes here and the scan runs on every
    preflight, so peak memory stays flat. `surrogateescape` also keeps a path that
    is not valid UTF-8 testable instead of replacing the bytes that identify it.
    """
    command = ["git", "-C", str(root), "-c", "core.fsmonitor=false", "ls-files", "-z"]
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_git_env()
        )
    except OSError as exc:
        raise WorkflowError(f"git ls-files failed: {exc}") from exc
    pending = b""
    stderr = b""
    try:
        for chunk in iter(lambda: process.stdout.read(65536), b""):
            pending += chunk
            *complete, pending = pending.split(b"\0")
            for record in complete:
                if record:
                    yield record.decode("utf-8", "surrogateescape")
        if pending:
            yield pending.decode("utf-8", "surrogateescape")
        stderr = process.stderr.read()
    finally:
        process.stdout.close()
        process.stderr.close()
        returncode = process.wait()
    if returncode != 0:
        raise WorkflowError(stderr.decode("utf-8", "replace").strip() or "git ls-files failed")


def _run_git(
    root: Path, *args: str, extra_env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = _git_env()
    if extra_env:
        env.update(extra_env)
    command = ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args]
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def _run_safe_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = _git_env()
    command = [
            "git",
            "-C",
            str(root),
            "--no-pager",
            "-c",
            "core.pager=cat",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "pager.diff=false",
            "-c",
            "diff.external=",
            *args,
        ]
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def _read_first_line(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").splitlines()[0]
    except (OSError, UnicodeError, IndexError):
        return None


def _has_valid_git_head(git_dir: Path) -> bool:
    head = _read_first_line(git_dir / "HEAD")
    if head is None:
        return False
    if re.fullmatch(r"[0-9A-Fa-f]{40}(?:[0-9A-Fa-f]{24})?", head):
        return True
    if not head.startswith("ref: refs/"):
        return False
    ref = head.removeprefix("ref: ")
    parts = ref.split("/")
    return (
        all(part not in {"", ".", ".."} for part in parts)
        and not CONTROL_CHARS.search(ref)
        and not any(char.isspace() or char in "~^:?*[\\" for char in ref)
        and "@{" not in ref
    )


def _is_reparse_point(path: Path) -> bool:
    """A Windows junction redirects the path without being a symlink to Python."""
    try:
        return bool(getattr(os.lstat(path), "st_reparse_tag", 0))
    except OSError:
        return False


def _is_link(path: Path) -> bool:
    return path.is_symlink() or _is_reparse_point(path)


def _has_valid_git_dir(git_dir: Path) -> bool:
    if not git_dir.is_dir() or _is_link(git_dir) or not _has_valid_git_head(git_dir):
        return False
    common_dir = git_dir
    commondir = _read_first_line(git_dir / "commondir")
    if commondir is not None:
        common_dir = Path(commondir)
        if not common_dir.is_absolute():
            common_dir = git_dir / common_dir
        try:
            common_dir = common_dir.resolve()
        except OSError:
            return False
    return (
        common_dir.is_dir()
        and not _is_link(common_dir)
        and (common_dir / "config").is_file()
        and (common_dir / "objects").is_dir()
        and (common_dir / "refs").is_dir()
    )


def _has_valid_git_marker(root: Path) -> bool:
    marker = root / ".git"
    if _is_link(marker):
        return False
    if marker.is_dir():
        return _has_valid_git_dir(marker)
    if not marker.is_file():
        return False
    first_line = _read_first_line(marker)
    if first_line is None:
        return False
    if not first_line.lower().startswith("gitdir:"):
        return False
    target = Path(first_line.split(":", 1)[1].strip())
    if not target.is_absolute():
        target = root / target
    return _has_valid_git_dir(target)


def find_repo_root(start: Path | str) -> Path | None:
    """Find a repo/state root even when Codex starts in a nested directory."""
    try:
        current = Path(start).resolve()
    except (OSError, TypeError, ValueError) as exc:
        raise WorkflowError(f"invalid working directory: {exc}") from exc
    if current.is_file():
        current = current.parent
    candidates = (current, *current.parents)
    for candidate in candidates:
        if _has_valid_git_marker(candidate):
            return candidate.resolve()
    result = _run_git(current, "rev-parse", "--show-toplevel")
    if result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip()).resolve()
    # The standalone fallback exists for a checkout that lost its Git metadata. It must
    # never reach the home directory or above: one stale state directory there would
    # otherwise gate every tool call in every non-Git directory beneath it.
    boundary = _home_boundary()
    for candidate in candidates:
        if boundary is not None and (candidate == boundary or candidate in boundary.parents):
            break
        state_dir = candidate / STATE_DIR
        if state_dir.is_dir() and not _is_link(state_dir):
            return candidate
    return None


def _home_boundary() -> Path | None:
    try:
        return Path.home().resolve()
    except (OSError, RuntimeError):
        return None


def state_path(root: Path, workflow: str) -> Path:
    filename = LIFECYCLE_FILE if workflow == "lifecycle" else PROJECT_INIT_FILE
    return root / STATE_DIR / filename


def require_contained_state(root: Path, target: Path) -> Path:
    """Refuse a state path that a link or junction redirects outside the repository.

    Only the state file itself was checked before, so a linked `.truedev-workflow`
    directory silently moved every read and write outside the repository.
    """
    base = root.resolve()
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise WorkflowError(f"workflow state path escapes the repository: {target}") from exc
    expected = base
    for part in relative.parts:
        expected = expected / part
        # A broken link does not exist, so the link test has to come first.
        if _is_link(expected):
            raise WorkflowError(
                f"workflow state path must not contain links or junctions: {expected}"
            )
        if not expected.exists():
            break
        try:
            resolved = expected.resolve(strict=True)
        except OSError as exc:
            raise WorkflowError(f"cannot resolve workflow state path {expected}: {exc}") from exc
        if resolved != expected:
            raise WorkflowError(
                f"workflow state path must stay inside the repository: "
                f"{expected} resolves to {resolved}"
            )
    return target


@contextmanager
def workflow_lock(root: Path, workflow: str):
    """Serialize state transitions with an OS advisory lock in Git metadata."""
    git_dir_result = _run_git(root, "rev-parse", "--absolute-git-dir")
    if git_dir_result.returncode != 0 or not git_dir_result.stdout.strip():
        # Emergency operations must remain available if an export loses .git.
        # Atomic state writes still prevent torn JSON; cross-process serialization
        # is unavailable until Git metadata is restored.
        yield
        return
    git_dir = Path(git_dir_result.stdout.strip()).resolve()
    lock_path = git_dir / "truedev-workflow-locks" / f"{workflow}.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
    except OSError as exc:
        raise WorkflowError(
            f"cannot create the state lock in {lock_path.parent}: {exc.strerror or type(exc).__name__}. "
            "The runner needs write access to the repository's .git directory; if a sandbox keeps "
            "it read-only, allow the runner to write there"
        ) from exc
    with handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise WorkflowError(f"timed out waiting for the {workflow} state lock") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_json(path: Path) -> dict[str, Any] | None:
    # Order matters: a broken link does not exist, so checking existence first made
    # tampering look like absence and let the caller conclude no workflow was active.
    if _is_link(path):
        raise WorkflowError(f"invalid workflow state {path}: expected a regular file")
    if not path.exists():
        return None
    if not path.is_file():
        raise WorkflowError(f"invalid workflow state {path}: expected a regular file")
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_STATE_BYTES:
            raise WorkflowError(f"invalid workflow state {path}: exceeds {MAX_STATE_BYTES} bytes")
        value = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"invalid workflow state {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise WorkflowError(f"invalid workflow state {path}: root must be an object")
    return value


def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, path)
        _fsync_directory(path.parent)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _validate_text(value: Any, field: str, *, maximum: int = 5000, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise WorkflowError(f"{field} must be a string")
    if not allow_empty and not value.strip():
        raise WorkflowError(f"{field} must not be empty")
    if len(value) > maximum:
        raise WorkflowError(f"{field} exceeds {maximum} characters")
    if CONTROL_CHARS.search(value):
        raise WorkflowError(f"{field} contains control characters")
    return value


def _validate_timestamp(value: Any, field: str) -> str:
    text = _validate_text(value, field, maximum=64)
    # fromisoformat reads a trailing "Z" only from Python 3.11 on.
    readable = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = dt.datetime.fromisoformat(readable)
    except ValueError as exc:
        raise WorkflowError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != dt.timedelta(0):
        raise WorkflowError(f"{field} must be an ISO-8601 UTC timestamp")
    return text


def _definition(workflow: str) -> tuple[tuple[str, ...], frozenset[str], str]:
    if workflow == "lifecycle":
        return LIFECYCLE_STEPS, LIFECYCLE_USER_GATES, "current_step"
    if workflow == "project-init":
        return PROJECT_PHASES, PROJECT_USER_GATES, "current_phase"
    raise WorkflowError(f"unknown workflow: {workflow}")


def validate_state(state: Mapping[str, Any], workflow: str) -> None:
    order, user_gates, current_key = _definition(workflow)
    if state.get("schema_version") != SCHEMA_VERSION:
        found = state.get("schema_version")
        # Hooks show these messages to the model, so none of them quotes the state file.
        shown = found if isinstance(found, int) else "a value that is not a number"
        raise WorkflowError(
            f"unsupported {workflow} state schema: expected {SCHEMA_VERSION}, got {shown}"
        )
    if state.get("workflow") != workflow:
        raise WorkflowError(f"state workflow must be {workflow!r}")
    _validate_text(state.get("repo_root"), "repo_root")
    _validate_timestamp(state.get("started_at"), "started_at")
    _validate_timestamp(state.get("updated_at"), "updated_at")
    if workflow == "lifecycle":
        _validate_text(state.get("task"), "task")
        slice_ref = state.get("slice")
        if slice_ref is not None:
            _validate_slice_ref(slice_ref)
        recorded_head = state.get("head_sha")
        if recorded_head is not None and (
            not isinstance(recorded_head, str) or HEX_SHA.fullmatch(recorded_head) is None
        ):
            raise WorkflowError("head_sha must be a hexadecimal commit id")
        _validate_text(state.get("base_branch"), "base_branch", maximum=255)
        _validate_text(state.get("branch"), "branch", maximum=255)
        if not isinstance(state.get("awaiting_compact"), bool):
            raise WorkflowError("awaiting_compact must be boolean")
    else:
        _validate_text(state.get("project"), "project")
        _validate_text(state.get("spec"), "spec")

    current = state.get(current_key)
    if current not in order:
        raise WorkflowError(f"{current_key} must be one of {', '.join(order)}")
    steps = state.get("steps")
    if not isinstance(steps, dict) or set(steps) != set(order):
        raise WorkflowError("steps must contain exactly the declared workflow steps")

    current_index = order.index(current)
    for index, name in enumerate(order):
        item = steps[name]
        if not isinstance(item, dict):
            raise WorkflowError(f"steps.{name} must be an object")
        status = item.get("status")
        if not isinstance(status, str) or status not in VALID_STATUSES:
            raise WorkflowError(f"steps.{name}.status is invalid")
        expected_gate = "user" if name in user_gates else "auto"
        if item.get("gate") != expected_gate:
            raise WorkflowError(f"steps.{name}.gate must be {expected_gate!r}")
        if status == "awaiting_approval" and expected_gate != "user":
            raise WorkflowError(f"auto step {name} cannot await user approval")
        if index < current_index and status != "completed":
            raise WorkflowError(f"earlier step {name} must be completed")
        if index == current_index and status not in {"in_progress", "awaiting_approval", "completed"}:
            raise WorkflowError(f"current step {name} must be active or completed")
        if index > current_index and status != "pending":
            raise WorkflowError(f"later step {name} must remain pending")
        approved_at = item.get("approved_at")
        outcome = item.get("outcome")
        if outcome not in (None, "not_applicable", "pre_existing"):
            raise WorkflowError(f"steps.{name}.outcome is invalid")
        if outcome == "not_applicable" and (name != "COMPONENTS" or status != "completed"):
            raise WorkflowError("only a completed COMPONENTS step may be not_applicable")
        if outcome == "pre_existing":
            # Only project-init phases can be adopted from artifacts already on disk, and
            # only as an unbroken prefix: a phase cannot be adopted after a later one ran.
            if workflow != "project-init" or status != "completed" or name == order[-1]:
                raise WorkflowError(f"{name} cannot be recorded as pre-existing")
            if any(steps[earlier].get("outcome") != "pre_existing" for earlier in order[:index]):
                raise WorkflowError(f"pre-existing phase {name} must follow pre-existing phases only")
        if status == "completed" and expected_gate == "user" and outcome is None:
            _validate_timestamp(approved_at, f"steps.{name}.approved_at")
        elif approved_at is not None:
            raise WorkflowError(f"steps.{name}.approved_at is only valid for a completed user gate")

    current_status = steps[current]["status"]
    if current_status == "completed":
        if current_index != len(order) - 1:
            raise WorkflowError(f"non-final current step {current} cannot be completed")
        _validate_timestamp(state.get("finished_at"), "finished_at")
    elif "finished_at" in state:
        raise WorkflowError("finished_at is only valid after the final step is completed")
    _validate_integrity(state, order, current_key)

    history = state.get("history", [])
    if not isinstance(history, list) or len(history) > 1000:
        raise WorkflowError("history must be an array with at most 1000 entries")
    approval_receipts: list[tuple[str, str, int]] = []
    gate_receipts: list[tuple[str, int]] = []
    skip_receipts: list[tuple[str, int]] = []
    adopt_receipts: list[tuple[str, int]] = []
    for index, entry in enumerate(history):
        if not isinstance(entry, dict):
            raise WorkflowError(f"history[{index}] must be an object")
        event_at = _validate_timestamp(entry.get("at"), f"history[{index}].at")
        action = _validate_text(entry.get("action"), f"history[{index}].action", maximum=64)
        event_name = _validate_text(entry.get("name"), f"history[{index}].name", maximum=255)
        actor = _validate_text(entry.get("actor"), f"history[{index}].actor", maximum=64)
        if event_name not in order:
            raise WorkflowError(f"history[{index}].name is not a declared workflow step")
        if action == "gate":
            if event_name not in user_gates or actor != "codex":
                raise WorkflowError(f"history[{index}] is not a valid user gate receipt")
            gate_receipts.append((event_name, index))
        if action == "approve":
            if event_name not in user_gates or actor != "user-explicit":
                raise WorkflowError(f"history[{index}] is not a valid user approval receipt")
            approval_receipts.append((event_name, event_at, index))
        if action == "skip":
            if event_name != "COMPONENTS" or actor != "codex-not-applicable":
                raise WorkflowError(f"history[{index}] is not a valid not-applicable receipt")
            skip_receipts.append((event_name, index))
        if action == "adopt":
            if workflow != "project-init" or event_name not in user_gates or actor != "user-explicit":
                raise WorkflowError(f"history[{index}] is not a valid adoption receipt")
            adopt_receipts.append((event_name, index))
        if action == "revise" and (
            event_name not in user_gates
            or actor != "user-explicit"
            or entry.get("reason") not in REVISE_REASONS
        ):
            raise WorkflowError(f"history[{index}] is not a valid revision receipt")

    for name in user_gates:
        item = steps[name]
        if item.get("outcome") == "not_applicable":
            if len([receipt for receipt in skip_receipts if receipt[0] == name]) != 1:
                raise WorkflowError(f"not-applicable step {name} lacks exactly one skip receipt")
            if any(receipt[0] == name for receipt in approval_receipts):
                raise WorkflowError(f"not-applicable step {name} cannot have an approval receipt")
            continue
        if item.get("outcome") == "pre_existing":
            if len([receipt for receipt in adopt_receipts if receipt[0] == name]) != 1:
                raise WorkflowError(f"pre-existing phase {name} lacks exactly one adoption receipt")
            if any(receipt[0] == name for receipt in approval_receipts):
                raise WorkflowError(f"pre-existing phase {name} cannot have an approval receipt")
            continue
        if any(receipt[0] == name for receipt in adopt_receipts):
            raise WorkflowError(f"phase {name} has an adoption receipt without a pre-existing outcome")
        if any(receipt[0] == name for receipt in skip_receipts):
            raise WorkflowError(f"step {name} has a skip receipt without a not-applicable outcome")
        matching = [
            receipt
            for receipt in approval_receipts
            if receipt[:2] == (name, item.get("approved_at"))
        ]
        if item["status"] == "completed" and len(matching) != 1:
            raise WorkflowError(f"completed user gate {name} lacks exactly one matching approval receipt")
        if item["status"] == "completed" and not any(
            gate_name == name and gate_index < matching[0][2] for gate_name, gate_index in gate_receipts
        ):
            raise WorkflowError(f"completed user gate {name} lacks a preceding gate receipt")
        if item["status"] != "completed" and any(receipt[0] == name for receipt in approval_receipts):
            raise WorkflowError(f"incomplete user gate {name} cannot have an approval receipt")


def load_state(root: Path, workflow: str) -> dict[str, Any] | None:
    value = _read_json(require_contained_state(root, state_path(root, workflow)))
    if value is not None:
        validate_state(value, workflow)
        recorded_root = Path(value["repo_root"]).resolve()
        if recorded_root != root.resolve():
            raise WorkflowError(
                f"state belongs to a different repository root than {root.resolve()}"
            )
    return value


def save_state(root: Path, workflow: str, state: dict[str, Any]) -> None:
    state["updated_at"] = utc_now()
    validate_state(state, workflow)
    _atomic_write(require_contained_state(root, state_path(root, workflow)), state)


def _new_steps(order: Sequence[str], user_gates: Iterable[str]) -> dict[str, dict[str, Any]]:
    gates = set(user_gates)
    return {
        name: {
            "status": "in_progress" if index == 0 else "pending",
            "gate": "user" if name in gates else "auto",
            "approved_at": None,
            "outcome": None,
        }
        for index, name in enumerate(order)
    }


def _history(
    state: dict[str, Any], action: str, name: str, actor: str, *, at: str | None = None,
    reason: str | None = None,
) -> None:
    entry = {"at": at or utc_now(), "action": action, "name": name, "actor": actor}
    if reason is not None:
        entry["reason"] = reason
    state.setdefault("history", []).append(entry)


def detect_default_branch(root: Path) -> str:
    symbolic = _run_git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if symbolic.returncode == 0 and symbolic.stdout.strip().startswith("origin/"):
        branch = symbolic.stdout.strip().split("/", 1)[1]
        target = _run_git(root, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{branch}")
        if target.returncode == 0:
            return branch
    raise WorkflowError("cannot determine the default branch from origin/HEAD; pass --base explicitly")


def _validate_slice_ref(value: Any) -> str:
    text = _validate_text(value, "slice", maximum=255).replace("\\", "/")
    path = PurePosixPath(text)
    if (
        path.is_absolute()
        or ":" in text
        or any(part in {"", ".", ".."} for part in path.parts)
        or any(SAFE_PATH_COMPONENT.fullmatch(part) is None for part in path.parts[:-1])
        or re.fullmatch(r"slice-[A-Za-z0-9._-]+\.md", path.name) is None
    ):
        raise WorkflowError(
            "slice must be a repository-relative <plan-dir>/slice-*.md path with safe path components"
        )
    return path.as_posix()


def _one_line(value: Any) -> str:
    """Keep one status field on one line, even for state written by an older version."""
    return CONTROL_CHARS.sub(" ", str(value))


def head_sha(root: Path) -> str | None:
    result = _run_git(root, "rev-parse", "--verify", "HEAD")
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value if HEX_SHA.fullmatch(value) else None


def current_branch(root: Path) -> str:
    result = _run_git(root, "branch", "--show-current")
    if result.returncode != 0:
        return GIT_UNAVAILABLE
    branch = result.stdout.strip()
    if not branch:
        return DETACHED_HEAD
    return branch


def rebasing_branch(root: Path) -> str | None:
    """The branch an unfinished rebase returns to; HEAD is detached until it ends."""
    located = _run_git(root, "rev-parse", "--absolute-git-dir")
    if located.returncode != 0:
        return None
    for directory in ("rebase-merge", "rebase-apply"):
        head_name = _read_first_line(Path(located.stdout.strip()) / directory / "head-name")
        if head_name is not None and head_name.startswith("refs/heads/"):
            return head_name[len("refs/heads/"):]
    return None


def require_lifecycle_branch(
    root: Path, state: Mapping[str, Any], *, during_rebase: bool = False
) -> None:
    """Hold the workflow to its branch.

    `during_rebase` is for the hooks: a rebase of that branch that stopped on a conflict
    has to be finished or aborted with the same tools the guard refuses. Transitions
    stay refused until it ends.
    """
    if state.get("finished_at"):
        # Nothing is left to guard, and merging a finished slice usually leaves its branch.
        return
    recorded = _validate_text(state.get("branch"), "branch", maximum=255)
    active = current_branch(root)
    if recorded in BRANCH_SENTINELS:
        # A sentinel never identifies a commit, so it must not satisfy the guard even
        # when the current lookup reports the same placeholder.
        raise BranchMismatchError(
            f"lifecycle is bound to the placeholder {recorded!r} instead of a real branch; "
            "restore Git metadata and recover onto a named branch, or abandon the workflow"
        )
    if active == DETACHED_HEAD and rebasing_branch(root) == recorded:
        if during_rebase:
            return
        raise BranchMismatchError(
            f"a rebase of {recorded!r} is in progress; finish it with git rebase --continue or "
            "undo it with git rebase --abort first"
        )
    if active != recorded:
        raise BranchMismatchError(
            f"lifecycle started on branch {recorded!r}, but the active branch is {active!r}; "
            "switch back or recover the workflow before mutating"
        )


def hooks_bundled() -> bool:
    """Whether this copy of the runner ships beside the plugin's lifecycle hooks.

    The directory edition copies the runner into each skill and bundles no hooks, so
    the answer comes from what was actually installed, not from a flag that could lie.
    """
    try:
        return (Path(__file__).resolve().parents[1] / "hooks" / "hooks.json").is_file()
    except (OSError, IndexError):
        return False


def _enforcement_label() -> str:
    """Name only the protection the runner can vouch for.

    Codex runs a hook only while the user trusts it, and asks again after an update. That
    decision is not visible from here, so bundled hooks are never reported as running.
    """
    if hooks_bundled():
        return "integrity check; bundled hooks act only after you trust them in /hooks (not checked here)"
    return "integrity check (this edition bundles no hooks)"


# Settings under which `git add` may trust the index instead of looking at a file.
FINGERPRINT_GIT_CONFIG = ("-c", "core.ignoreStat=false", "-c", "core.untrackedCache=false")


def _clear_index_trust_flags(root: Path, env: Mapping[str, str]) -> str | None:
    """Drop assume-unchanged and skip-worktree bits from the temporary index copy.

    A copied index keeps both bits, and `git add -A` then leaves an edited path at
    its old blob, so changed evidence fingerprints as intact. Paths stay bytes end to
    end so a name that is not valid UTF-8 is cleared rather than skipped. Each bit
    needs its own `update-index` call: given both, Git applies only one of them.
    Returns an error message, or None.
    """
    git_env = _git_env()
    git_env.update(env)
    base = ["git", "-C", str(root), "-c", "core.fsmonitor=false", *FINGERPRINT_GIT_CONFIG]
    try:
        listed = subprocess.run([*base, "ls-files", "-v", "-z"], capture_output=True, env=git_env, check=False)
    except OSError as exc:
        return f"git ls-files failed: {exc}"
    if listed.returncode != 0:
        return listed.stderr.decode("utf-8", "replace").strip() or "git ls-files failed"
    records = [record for record in listed.stdout.split(b"\0") if len(record) > 2]
    # `ls-files -v` tags assume-unchanged entries in lower case and skip-worktree as S/s.
    assumed = [record[2:] for record in records if record[:1].islower()]
    skipped = [record[2:] for record in records if record[:1] in (b"S", b"s")]
    for flag, paths in (("--no-assume-unchanged", assumed), ("--no-skip-worktree", skipped)):
        if not paths:
            continue
        try:
            cleared = subprocess.run(
                [*base, "update-index", flag, "-z", "--stdin"],
                input=b"\0".join(paths) + b"\0",
                capture_output=True,
                env=git_env,
                check=False,
            )
        except OSError as exc:
            return f"git update-index failed: {exc}"
        if cleared.returncode != 0:
            return cleared.stderr.decode("utf-8", "replace").strip() or "git update-index failed"
    return None


def working_tree_fingerprint(root: Path) -> dict[str, Any]:
    """Hash HEAD and every non-ignored file without touching the user's index.

    A copy of the index keeps Git's stat cache, so only changed files are rehashed.
    Its assume-unchanged and skip-worktree bits are cleared first, so no tracked path
    is exempt from being looked at. `git add` into that copy writes unreferenced
    objects that `git gc` later prunes; nothing is staged, committed, or referenced.
    A failure is reported, never raised: a repository this cannot hash must still be
    workable, and "unchecked" is recorded as such rather than read as "clean".
    """
    result: dict[str, Any] = {"head": head_sha(root), "tree": None}
    located = _run_git(root, "rev-parse", "--git-path", "index")
    if located.returncode != 0:
        result["error"] = _one_line(located.stderr.strip() or "cannot locate the Git index")[:500]
        return result
    index_path = Path(located.stdout.strip())
    if not index_path.is_absolute():
        index_path = root / index_path
    with tempfile.TemporaryDirectory(prefix="truedev-integrity-") as temp:
        temp_index = Path(temp) / "index"
        try:
            if index_path.is_file():
                shutil.copyfile(index_path, temp_index)
        except OSError as exc:
            result["error"] = _one_line(f"cannot copy the Git index: {exc}")[:500]
            return result
        env = {"GIT_INDEX_FILE": str(temp_index)}
        failure = _clear_index_trust_flags(root, env)
        if failure is not None:
            result["error"] = _one_line(failure)[:500]
            return result
        added = _run_git(
            root, *FINGERPRINT_GIT_CONFIG, "-c", "advice.addIgnoredFile=false", "add", "-A", extra_env=env
        )
        if added.returncode != 0:
            result["error"] = _one_line(added.stderr.strip() or "git add failed")[:500]
            return result
        written = _run_git(root, "write-tree", extra_env=env)
    tree = written.stdout.strip()
    if written.returncode != 0 or HEX_SHA.fullmatch(tree) is None:
        result["error"] = _one_line(written.stderr.strip() or "git write-tree failed")[:500]
        return result
    result["tree"] = tree
    return result


def _validate_integrity(state: Mapping[str, Any], order: Sequence[str], current_key: str) -> None:
    record = state.get("integrity")
    if record is None:
        return
    if not isinstance(record, dict):
        raise WorkflowError("integrity must be an object")
    if record.get("step") != state.get(current_key):
        raise WorkflowError("integrity must belong to the current step")
    if state["steps"][record["step"]]["status"] != "awaiting_approval":
        raise WorkflowError("integrity is only valid while the current gate awaits approval")
    for field in ("head", "tree"):
        value = record.get(field)
        if value is not None and (not isinstance(value, str) or HEX_SHA.fullmatch(value) is None):
            raise WorkflowError(f"integrity.{field} must be a hexadecimal object id")
    _validate_timestamp(record.get("taken_at"), "integrity.taken_at")
    if record.get("tree") is None:
        _validate_text(record.get("error"), "integrity.error", maximum=500)
    elif "error" in record:
        raise WorkflowError("integrity.error is only valid without a tree")
    if set(record) - {"step", "head", "tree", "taken_at", "error"}:
        raise WorkflowError("integrity has unsupported fields")


def _integrity_snapshot(root: Path, step: str) -> dict[str, Any]:
    snapshot = working_tree_fingerprint(root)
    snapshot["step"] = step
    snapshot["taken_at"] = utc_now()
    return snapshot


def compare_integrity(root: Path, record: Mapping[str, Any] | None) -> tuple[str, list[str], str]:
    """Return (verdict, changed paths, detail) for an open gate's snapshot.

    The verdict is "intact", "changed", "unavailable", or "not-recorded" (a gate opened
    by a version that took no snapshot).
    """
    if record is None:
        return "not-recorded", [], "this gate was opened without a snapshot"
    if record.get("tree") is None:
        return "unavailable", [], str(record.get("error") or "no snapshot was taken")
    now = working_tree_fingerprint(root)
    if now.get("tree") is None:
        return "unavailable", [], str(now.get("error") or "the working tree could not be hashed")
    changed: list[str] = []
    if now.get("head") != record.get("head"):
        changed.append(f"HEAD moved {record.get('head') or '(none)'} -> {now.get('head') or '(none)'}")
    if now["tree"] != record["tree"]:
        diff = _run_git(root, "diff", "--name-only", "-z", "--no-renames", record["tree"], now["tree"])
        names = [name for name in diff.stdout.split("\0") if name] if diff.returncode == 0 else []
        changed.extend(_one_line(name) for name in names)
        if not names:
            changed.append("working tree differs (paths unavailable)")
    if not changed:
        return "intact", [], ""
    return "changed", changed, ""


def _describe_changes(changed: Sequence[str]) -> str:
    shown = list(changed[:INTEGRITY_PATH_LIMIT])
    if len(changed) > INTEGRITY_PATH_LIMIT:
        shown.append(f"... and {len(changed) - INTEGRITY_PATH_LIMIT} more")
    return ", ".join(shown)


def _repo_root_or_error(cwd: str | Path | None = None) -> Path:
    root = find_repo_root(Path(cwd or Path.cwd()))
    if root is None:
        raise WorkflowError("run this command inside a Git repository")
    return root


def _lock_workflow(workflow: str):
    def decorate(function):
        @wraps(function)
        def locked(*args, **kwargs):
            root = _repo_root_or_error()
            with workflow_lock(root, workflow):
                return function(*args, **kwargs)

        return locked

    return decorate


def _lock_named_workflow(function):
    @wraps(function)
    def locked(workflow: str, *args, **kwargs):
        root = _repo_root_or_error()
        with workflow_lock(root, workflow):
            return function(workflow, *args, **kwargs)

    return locked


SECRET_STORE_DIRS = frozenset({"secrets"})
SECRET_FILE_STEMS = frozenset({"secret", "secrets"})
# Extensions that carry configuration data rather than program text.
SECRET_DATA_SUFFIXES = frozenset(
    {"cfg", "conf", "env", "ini", "json", "properties", "toml", "txt", "yaml", "yml"}
)
# Extensions that are program text or documentation; a file named `secrets.ts` is a
# module, not a credential store.
NON_SECRET_SUFFIXES = frozenset(
    {
        "adoc", "bash", "c", "cc", "cjs", "clj", "cpp", "cs", "css", "erl", "ex", "exs",
        "go", "gradle", "h", "hpp", "html", "java", "js", "json5", "jsx", "kt", "kts",
        "lock", "lua", "md", "mdx", "mjs", "php", "pl", "ps1", "psm1", "py", "pyi", "r",
        "rb", "rs", "rst", "scala", "scss", "sh", "sql", "svelte", "swift", "tf", "ts",
        "tsx", "vue", "zsh",
    }
)
# Qualifiers that mark a checked-in placeholder rather than a real credential file.
NON_SECRET_QUALIFIERS = frozenset(
    {
        "dist", "example", "fixture", "fixtures", "mock", "sample", "schema", "spec",
        "template", "test", "tests",
    }
)


def _is_secret_store_file(parts: Sequence[str]) -> bool:
    """Detect conventional secret stores without flagging ordinary source names."""
    basename = parts[-1]
    segments = basename.split(".")
    suffix = segments[-1] if len(segments) > 1 else ""
    if suffix in NON_SECRET_SUFFIXES:
        return False
    if any(segment in NON_SECRET_QUALIFIERS for segment in segments[1:-1]):
        return False
    if any(directory in SECRET_STORE_DIRS for directory in parts[:-1]):
        return True
    return segments[0] in SECRET_FILE_STEMS and suffix in SECRET_DATA_SUFFIXES


def is_sensitive_path(path: str) -> bool:
    normalized = path.replace("\\", "/").strip('"').lower()
    parts = [part for part in normalized.split("/") if part]
    if not parts:
        return False
    basename = parts[-1] = parts[-1].rstrip(" .") or parts[-1]
    if basename in {".env.example", ".env.sample", ".env.template"}:
        return False
    if basename == ".env" or basename.startswith(".env.") or basename.endswith(".env"):
        return True
    if STATE_DIR in parts:
        return True
    if basename in {
        ".npmrc",
        ".pypirc",
        "auth.json",
        "kubeconfig",
        "terraform.tfstate",
        "terraform.tfstate.backup",
    }:
        return True
    if _is_secret_store_file(parts):
        return True
    if re.fullmatch(r"credentials(?:\.(?:json|ya?ml|toml|ini))?", basename):
        return True
    if re.fullmatch(r"client_secret[^/]*\.json", basename):
        return True
    if re.fullmatch(r"id_(?:rsa|dsa|ecdsa|ed25519)(?!\.pub).*", basename):
        return True
    if basename.startswith("serviceaccount") and basename.endswith(".json"):
        return True
    if basename == "application_default_credentials.json":
        return True
    if len(parts) >= 2 and parts[-2:] == [".docker", "config.json"]:
        return True
    return basename.endswith((".key", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".tfstate"))


def require_state_ignored(root: Path, workflow: str) -> None:
    relative = state_path(root, workflow).relative_to(root).as_posix()
    tracked = _run_git(root, "ls-files", "--error-unmatch", relative)
    if tracked.returncode == 0:
        raise WorkflowError(f"workflow state is already tracked by Git: {relative}")
    # Checking only the active file let a rule such as `.truedev-workflow/lifecycle.json`
    # pass while archived receipts under history/ stayed committable. Require a rule that
    # covers the directory, using probe names that no workflow ever writes: finished
    # receipts are archived as .json, abandoned and replaced states as .state.
    probe = f"{STATE_DIR}/history/ignore-probe"
    for candidate in (relative, f"{probe}.json", f"{probe}.state"):
        ignored = _run_git(root, "check-ignore", "--quiet", "--no-index", candidate)
        if ignored.returncode != 0:
            raise WorkflowError(
                f"workflow state is not ignored by Git: add {STATE_DIR}/ to .gitignore "
                f"before starting (uncovered path: {candidate})"
            )


def _new_lifecycle_state(root: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Build a fresh lifecycle state; `start` and `recover --rebuild` share it."""
    branch = current_branch(root)
    if branch == DETACHED_HEAD:
        raise WorkflowError("detached HEAD is not supported by lifecycle start; switch to a named branch")
    if branch in BRANCH_SENTINELS:
        raise WorkflowError(f"lifecycle start requires a named branch, but Git reported {branch}")
    now = utc_now()
    slice_ref = _validate_slice_ref(args.slice) if args.slice is not None else None
    return {
        "schema_version": SCHEMA_VERSION,
        "workflow": "lifecycle",
        "repo_root": str(root),
        "task": args.task,
        "slice": slice_ref,
        "base_branch": args.base or detect_default_branch(root),
        "branch": branch,
        "head_sha": head_sha(root),
        "started_at": now,
        "updated_at": now,
        "current_step": LIFECYCLE_STEPS[0],
        "awaiting_compact": False,
        "steps": _new_steps(LIFECYCLE_STEPS, LIFECYCLE_USER_GATES),
        "history": [],
    }


@_lock_workflow("lifecycle")
def lifecycle_start(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    path = state_path(root, "lifecycle")
    if path.exists():
        raise WorkflowError(f"an active lifecycle already exists: {path}")
    require_state_ignored(root, "lifecycle")
    state = _new_lifecycle_state(root, args)
    _history(state, "start", LIFECYCLE_STEPS[0], "codex")
    save_state(root, "lifecycle", state)
    print(f"Started lifecycle for {args.task!r} on branch {state['branch']!r}.")
    return 0


@_lock_workflow("project-init")
def project_start(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    path = state_path(root, "project-init")
    if path.exists():
        raise WorkflowError(f"an active project-init workflow already exists: {path}")
    require_state_ignored(root, "project-init")
    now = utc_now()
    entry = getattr(args, "from_phase", None) or PROJECT_PHASES[0]
    if entry not in PROJECT_PHASES[:-1]:
        raise WorkflowError(
            "--from must name a phase before FINALIZE: " + ", ".join(PROJECT_PHASES[:-1])
        )
    if entry != PROJECT_PHASES[0] and not getattr(args, "user_confirmed", False):
        raise WorkflowError(
            "entering at a later phase skips gates whose artifacts already exist; it requires "
            "--user-confirmed after the user has seen which phases are being adopted"
        )
    steps = _new_steps(PROJECT_PHASES, PROJECT_USER_GATES)
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "workflow": "project-init",
        "repo_root": str(root),
        "project": args.project,
        "spec": args.spec,
        "started_at": now,
        "updated_at": now,
        "current_phase": entry,
        "steps": steps,
        "history": [],
    }
    entry_index = PROJECT_PHASES.index(entry)
    for phase in PROJECT_PHASES[:entry_index]:
        # Adopted, not approved: the artifact was there before this run, so no gate opened
        # and no approval exists. The receipt records the user decision to enter here.
        steps[phase]["status"] = "completed"
        steps[phase]["outcome"] = "pre_existing"
        _history(state, "adopt", phase, "user-explicit", at=now)
    steps[entry]["status"] = "in_progress"
    _history(state, "start", entry, "codex")
    save_state(root, "project-init", state)
    adopted = ", ".join(PROJECT_PHASES[:entry_index]) or "none"
    print(f"Started project-init for {args.project!r} at {entry} (adopted as pre-existing: {adopted}).")
    return 0


def _require_compact_checkpoint_closed(state: Mapping[str, Any]) -> None:
    """No step may move while the compact checkpoint is open.

    The pre-tool hook used to be the only thing holding this line. Checking it in the
    runner keeps the checkpoint real in the edition that bundles no hooks, and closes
    the gap where runner commands were allowed through while it was open.
    """
    if not state.get("awaiting_compact"):
        return
    current = state["current_step"]
    if hooks_bundled():
        how = (
            "ask the user to compact the Codex task; that clears the checkpoint only when the "
            "bundled hooks are trusted in /hooks. If it is still open once the user confirms the "
            "task was compacted, run skip-compact --user-confirmed"
        )
    else:
        how = (
            "ask the user to compact the Codex task, then run skip-compact --user-confirmed once "
            "they confirm it is done"
        )
    raise WorkflowError(f"the compact checkpoint before {current} is still open; {how}")


@_lock_named_workflow
def _transition(
    workflow: str,
    action: str,
    name: str,
    *,
    user_confirmed: bool = False,
    accept_changes: bool = False,
    reason: str | None = None,
) -> int:
    root = _repo_root_or_error()
    state = load_state(root, workflow)
    if state is None:
        raise WorkflowError(f"no active {workflow} workflow")
    if workflow == "lifecycle":
        require_lifecycle_branch(root, state)
        _require_compact_checkpoint_closed(state)
    order, user_gates, current_key = _definition(workflow)
    current = state[current_key]
    if name.upper() != current:
        raise WorkflowError(f"requested {name.upper()}, but current step is {current}")
    item = state["steps"][current]
    if accept_changes and action != "approve":
        raise WorkflowError("--accept-changes applies only to approving a gate")

    if action == "gate":
        if current not in user_gates:
            raise WorkflowError(f"{current} is not a user gate")
        if item["status"] != "in_progress":
            raise WorkflowError(f"{current} must be in_progress before opening its approval gate")
        # A tracked state file would change the tree it is fingerprinting.
        require_state_ignored(root, workflow)
        item["status"] = "awaiting_approval"
        state["integrity"] = _integrity_snapshot(root, current)
        _history(state, "gate", current, "codex")
        save_state(root, workflow, state)
        print(f"{current} is awaiting explicit user approval.")
        if state["integrity"]["tree"] is None:
            print(f"integrity: unavailable ({_one_line(state['integrity']['error'])}); this gate is not checked.")
        else:
            print("integrity: snapshot recorded; changes before approval will be refused.")
        return 0

    if action == "revise":
        if item["status"] != "awaiting_approval":
            raise WorkflowError(f"{current} has no open gate to revise")
        if not user_confirmed:
            raise WorkflowError("revise requires --user-confirmed after the user asked for more work")
        item["status"] = "in_progress"
        state.pop("integrity", None)
        _history(state, "revise", current, "user-explicit", reason=reason)
        save_state(root, workflow, state)
        print(f"{current} is in progress again ({reason}); earlier approvals are unchanged.")
        print("Present the new evidence and open the gate again when the work is done.")
        return 0

    transition_at: str | None = None
    if action == "approve":
        if current not in user_gates:
            raise WorkflowError(f"{current} is not a user gate")
        if item["status"] != "awaiting_approval":
            raise WorkflowError(f"{current} is not awaiting approval")
        if not user_confirmed:
            raise WorkflowError("approval requires --user-confirmed after an explicit user message")
        verdict, changed, detail = compare_integrity(root, state.get("integrity"))
        if verdict == "changed":
            if not accept_changes:
                raise WorkflowError(
                    f"{current} cannot be approved: the repository changed while its gate was open "
                    f"({len(changed)}: {_describe_changes(changed)}). Show the user these changes; "
                    f"`{workflow} status --all-changes` lists every path. "
                    "Only if the user accepts them as part of what they approve, rerun with "
                    "--user-confirmed --accept-changes"
                )
            _history(state, "accept-changes", current, "user-explicit")
            print(f"integrity: {len(changed)} change(s) accepted by the user: {_describe_changes(changed)}")
        elif verdict in {"unavailable", "not-recorded"}:
            _history(state, "integrity-unchecked", current, "codex")
            print(f"integrity: not checked ({_one_line(detail)}); approval recorded without it.")
        else:
            print("integrity: intact since the gate opened.")
        state.pop("integrity", None)
        transition_at = utc_now()
        item["approved_at"] = transition_at
        actor = "user-explicit"
    elif action == "finish":
        if current in user_gates:
            raise WorkflowError(f"{current} requires gate then approve, not finish")
        if item["status"] != "in_progress":
            raise WorkflowError(f"{current} is not in progress")
        actor = "codex"
    else:
        raise WorkflowError(f"unsupported transition action: {action}")

    item["status"] = "completed"
    _history(state, action, current, actor, at=transition_at)
    index = order.index(current)
    if index + 1 < len(order):
        next_name = order[index + 1]
        state[current_key] = next_name
        state["steps"][next_name]["status"] = "in_progress"
        if workflow == "lifecycle" and current == "PLAN":
            state["awaiting_compact"] = True
        _history(state, "enter", next_name, "codex")
        message = f"{current} completed; {next_name} is now in progress."
    else:
        state["finished_at"] = utc_now()
        message = f"{current} completed; {workflow} is finished."
    save_state(root, workflow, state)
    print(message)
    return 0


@_lock_workflow("lifecycle")
def lifecycle_skip_components(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    state = load_state(root, "lifecycle")
    if state is None:
        raise WorkflowError("no active lifecycle workflow")
    require_lifecycle_branch(root, state)
    _require_compact_checkpoint_closed(state)
    if args.step != "COMPONENTS" or state["current_step"] != "COMPONENTS":
        raise WorkflowError("only the active COMPONENTS step can be marked not applicable")
    item = state["steps"]["COMPONENTS"]
    if item["status"] != "in_progress":
        raise WorkflowError("COMPONENTS must be in_progress before it can be skipped")
    item["status"] = "completed"
    item["outcome"] = "not_applicable"
    _history(state, "skip", "COMPONENTS", "codex-not-applicable")
    state["current_step"] = "IMPLEMENT"
    state["steps"]["IMPLEMENT"]["status"] = "in_progress"
    _history(state, "enter", "IMPLEMENT", "codex")
    save_state(root, "lifecycle", state)
    print("COMPONENTS marked not applicable for non-UI work; IMPLEMENT is now in progress.")
    return 0


def _archive_raw_state(root: Path, workflow: str, label: str) -> Path:
    source = require_contained_state(root, state_path(root, workflow))
    if not source.exists():
        raise WorkflowError(f"no active {workflow} workflow")
    if _is_link(source) or not source.is_file():
        raise WorkflowError(f"refusing to archive non-regular workflow state: {source}")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = require_contained_state(
        root, root / STATE_DIR / "history" / f"{stamp}-{workflow}-{label}.state"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent)
    try:
        # No size limit here: a state too large to load still has to be cleared.
        with os.fdopen(fd, "wb") as handle, source.open("rb") as original:
            shutil.copyfileobj(original, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, destination)
        _fsync_directory(destination.parent)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return destination


@_lock_named_workflow
def abandon_workflow(workflow: str, *, user_confirmed: bool) -> int:
    if not user_confirmed:
        raise WorkflowError("abandon requires --user-confirmed after an explicit user message")
    root = _repo_root_or_error()
    source = state_path(root, workflow)
    destination = _archive_raw_state(root, workflow, "abandoned")
    source.unlink(missing_ok=True)
    print(f"Abandoned {workflow}; preserved the original state at {destination}")
    return 0


@_lock_workflow("lifecycle")
def recover_lifecycle_branch(*, accept_current_branch: bool, user_confirmed: bool) -> int:
    if not accept_current_branch or not user_confirmed:
        raise WorkflowError(
            "recovery requires --accept-current-branch and --user-confirmed after an explicit user decision"
        )
    root = _repo_root_or_error()
    state = load_state(root, "lifecycle")
    if state is None:
        raise WorkflowError("no active lifecycle workflow")
    active = current_branch(root)
    if active == DETACHED_HEAD:
        raise WorkflowError(
            "cannot recover lifecycle onto detached HEAD; switch to a named branch first"
        )
    if active == GIT_UNAVAILABLE:
        raise WorkflowError(
            "cannot recover lifecycle while Git metadata is unavailable; restore the repository "
            "first, or abandon the workflow with --user-confirmed"
        )
    if active == state["branch"]:
        raise WorkflowError("lifecycle already matches the active branch; no recovery is needed")
    previous = state["branch"]
    destination = _archive_raw_state(root, "lifecycle", "before-branch-recovery")
    state["branch"] = active
    _history(state, "recover", state["current_step"], "user-explicit")
    save_state(root, "lifecycle", state)
    print(f"Recovered lifecycle branch {previous!r} -> {active!r}; original state: {destination}")
    return 0


@_lock_workflow("lifecycle")
def rebuild_lifecycle(args: argparse.Namespace) -> int:
    """Recreate a lost or unusable state file. Nothing on disk proves an approval.

    A repository can outlive its state file: a stray delete, a fresh checkout, a
    different machine. Without this the slice is stranded — with no state the plugin
    is inert, so the gates that were protecting the work simply stop existing, and the
    only route back was to start over and lose the recorded task. The rebuild puts the
    gates back at the beginning rather than inferring how far the run had got: commits
    and touched test files show that work happened, never that anyone approved it, and
    an over-generous reconstruction retires every remaining gate in silence.
    """
    if not args.user_confirmed:
        raise WorkflowError(
            "rebuilding restarts the step sequence and keeps no approvals; it requires "
            "--user-confirmed after the user has been shown what will be rebuilt"
        )
    if not args.task:
        raise WorkflowError("rebuilding requires --task, because the lost state held it")
    root = _repo_root_or_error()
    require_state_ignored(root, "lifecycle")
    archived: Path | None = None
    if _state_is_present(state_path(root, "lifecycle")):
        # Unusable, but still the only record of what happened. Keep the bytes.
        archived = _archive_raw_state(root, "lifecycle", "before-rebuild")
    state = _new_lifecycle_state(root, args)
    _history(state, "rebuild", LIFECYCLE_STEPS[0], "user-explicit")
    save_state(root, "lifecycle", state)
    origin = f"; previous state kept at {archived}" if archived is not None else ""
    print(
        f"Rebuilt lifecycle for {args.task!r} on branch {state['branch']!r} at "
        f"{LIFECYCLE_STEPS[0]}; every user gate is pending because no artifact proves "
        f"an approval{origin}."
    )
    return 0


@_lock_workflow("lifecycle")
def release_compact_gate(*, user_confirmed: bool) -> int:
    if not user_confirmed:
        raise WorkflowError("compact release requires --user-confirmed after an explicit user message")
    root = _repo_root_or_error()
    state = load_state(root, "lifecycle")
    if state is None:
        raise WorkflowError("no active lifecycle workflow")
    require_lifecycle_branch(root, state)
    if not state["awaiting_compact"]:
        raise WorkflowError("the lifecycle compact gate is not active")
    state["awaiting_compact"] = False
    _history(state, "release-compact", state["current_step"], "user-explicit")
    save_state(root, "lifecycle", state)
    print("Released the compact gate after explicit user confirmation.")
    return 0


def _configured_plan_dir(root: Path, plan_dir_arg: str | None) -> str:
    """Prefer the explicit flag, then the committed project file, then the default."""
    if plan_dir_arg is not None:
        return plan_dir_arg.replace("\\", "/")
    config = load_project_config(root)
    if config is not None and isinstance(config.get("plan_dir"), str) and config["plan_dir"]:
        return config["plan_dir"]
    return DEFAULT_PLAN_DIR


def _resolve_plan_dir(root: Path, plan_dir_arg: str) -> Path:
    plan_dir = (root / plan_dir_arg).resolve()
    try:
        plan_dir.relative_to(root.resolve())
    except ValueError as exc:
        raise WorkflowError("plan directory must stay inside the repository") from exc
    if not plan_dir.is_dir():
        raise WorkflowError(f"plan directory does not exist: {plan_dir}")
    return plan_dir


def _scan_slices(root: Path, plan_dir: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Parse every slice file once; validation and selection both read this."""
    records: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    for path in sorted(plan_dir.glob("slice-*.md")):
        if path.is_symlink():
            problems.append(f"slice file must not be a symlink: {path.name}")
            continue
        match = re.fullmatch(r"slice-(\d{3})-[^/\\]+\.md", path.name)
        if not match:
            problems.append(f"invalid slice filename: {path.name}")
            continue
        slice_id = f"slice-{match.group(1)}"
        if slice_id in records:
            problems.append(f"duplicate slice id: {slice_id}")
            continue
        relative = path.relative_to(root.resolve()).as_posix()
        try:
            _validate_slice_ref(relative)
        except WorkflowError:
            problems.append(
                f"{relative}: lifecycle start refuses this path; rename it so that every part "
                "uses only ASCII letters, digits, '.', '_', or '-'"
            )
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise WorkflowError(f"cannot read slice file {path.name} as UTF-8: {exc}") from exc
        dependency_match = re.search(r"(?mi)^Depends on:\s*(.+?)\s*$", text)
        if dependency_match is None:
            problems.append(f"{path.name}: missing Depends on header")
            dependencies: list[str] = []
        else:
            raw = dependency_match.group(1).strip()
            dependencies = [] if raw.lower() == "none" else [item.strip() for item in raw.split(",")]
        status_match = re.search(r"(?mi)^Status:\s*(.+?)\s*$", text)
        status = status_match.group(1).strip().lower() if status_match else "missing"
        records[slice_id] = {
            "file": path.name,
            "path": relative,
            "dependencies": dependencies,
            "status": status,
        }
    if not records:
        problems.append("no valid slice files found")
    for slice_id, record in records.items():
        for dependency in record["dependencies"]:
            if not re.fullmatch(r"slice-\d{3}", dependency):
                problems.append(f"{record['file']}: invalid dependency id {dependency!r}")
            elif dependency == slice_id:
                problems.append(f"{record['file']}: self dependency {dependency}")
            elif dependency not in records:
                problems.append(f"{record['file']}: missing dependency {dependency}")
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(slice_id: str, trail: list[str]) -> None:
        if slice_id in visiting:
            cycle = trail[trail.index(slice_id):] + [slice_id]
            problems.append("dependency cycle: " + " -> ".join(cycle))
            return
        if slice_id in visited:
            return
        visiting.add(slice_id)
        for dependency in records[slice_id]["dependencies"]:
            if dependency in records:
                visit(dependency, [*trail, dependency])
        visiting.remove(slice_id)
        visited.add(slice_id)

    for slice_id in records:
        visit(slice_id, [slice_id])
    return records, sorted(set(problems))


def validate_slices(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    plan_dir_arg = _configured_plan_dir(root, args.plan_dir)
    records, problems = _scan_slices(root, _resolve_plan_dir(root, plan_dir_arg))
    # Only here, not in the shared scan: a slice nobody can start does not stop
    # next-slice from offering another one that is ready.
    for record in records.values():
        if record["status"] == "missing":
            problems.append(f"{record['file']}: missing Status header")
        elif record["status"] not in SLICE_STATUSES:
            problems.append(
                f"{record['file']}: unknown status {record['status']!r}; use "
                + " or ".join(sorted(SLICE_STATUSES, reverse=True))
            )
    result = {"ok": not problems, "plan_dir": plan_dir_arg, "slices": records, "problems": problems}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not problems else 2


def next_slice(args: argparse.Namespace) -> int:
    """Pick the slice a new lifecycle should start on, and say why the others cannot.

    The skill used to describe this selection in prose and leave the reading to the
    model. A marker it misread would return the same slice forever, or skip a blocked
    one silently; the runner reads the same headers the template writes.
    """
    root = _repo_root_or_error()
    plan_dir_arg = _configured_plan_dir(root, args.plan_dir)
    records, problems = _scan_slices(root, _resolve_plan_dir(root, plan_dir_arg))
    if problems:
        print(json.dumps(
            {"next": None, "plan_dir": plan_dir_arg,
             "reason": "plan has structural problems; fix them first",
             "problems": problems}, ensure_ascii=False, indent=2))
        return 2
    completed = {sid for sid, rec in records.items() if rec["status"] == "completed"}
    unrecognized = sorted(sid for sid, rec in records.items() if rec["status"] not in SLICE_STATUSES)
    blocked: list[dict[str, Any]] = []
    chosen: dict[str, Any] | None = None
    for sid in sorted(records):
        rec = records[sid]
        if rec["status"] != "pending":
            continue
        unmet = [dep for dep in rec["dependencies"] if dep not in completed]
        if unmet:
            blocked.append({"id": sid, "file": rec["file"], "waiting_on": unmet})
        elif chosen is None:
            chosen = {"id": sid, "file": rec["file"], "path": rec["path"]}
    if chosen is not None:
        reason = "first pending slice whose dependencies are all completed"
    elif blocked:
        reason = "every pending slice waits on an incomplete dependency"
    elif unrecognized:
        reason = "no pending slice; some slices carry a status the runner does not recognize"
    else:
        reason = "every slice is completed"
    print(json.dumps(
        {"next": chosen, "plan_dir": plan_dir_arg, "reason": reason, "blocked": blocked,
         "unrecognized_status": [{"id": sid, "status": records[sid]["status"]} for sid in unrecognized],
         "completed": sorted(completed)},
        ensure_ascii=False, indent=2))
    return 0 if chosen is not None else 2


def _read_text_if_file(path: Path, limit: int = 256 * 1024) -> str | None:
    try:
        if not path.is_file() or _is_link(path) or path.stat().st_size > limit:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _mentions(path: Path, *needles: str) -> bool:
    text = _read_text_if_file(path)
    if text is None:
        return False
    lowered = text.lower()
    return any(needle in lowered for needle in needles)


def _makefile_target(root: Path, name: str) -> str | None:
    text = _read_text_if_file(root / "Makefile")
    if text is None:
        return None
    return f"make {name}" if re.search(rf"(?m)^{re.escape(name)}\s*:", text) else None


PYTHON_MARKERS = (
    "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "Pipfile", "poetry.lock",
    "pytest.ini", "ruff.toml", ".ruff.toml", ".flake8", "conftest.py",
)


def _python_markers(root: Path) -> list[Path]:
    """Every file that says this is a Python project, in a stable order."""
    found = [root / name for name in PYTHON_MARKERS if (root / name).is_file()]
    try:
        found.extend(sorted(path for path in root.glob("requirements*.txt") if path.is_file()))
    except OSError:
        pass
    if not found and _has_unittest_layout(root):
        found.append(root / "tests")
    return found


def _has_unittest_layout(root: Path) -> bool:
    tests = root / "tests"
    try:
        return tests.is_dir() and not _is_link(tests) and any(tests.glob("test_*.py"))
    except OSError:
        return False


def detect_project(root: Path) -> dict[str, Any]:
    """Describe how the repository builds, lints, and tests itself, without guessing.

    A command is reported only when the script that runs it exists. An empty answer is
    a valid answer; this must never be the thing that stops a run.
    """
    stack = "unknown"
    manager: str | None = None
    commands: dict[str, str | None] = {name: None for name in PROJECT_COMMANDS}
    has_ui = False
    domain: str | None = None
    integration: str | None = None

    package_json = _read_text_if_file(root / "package.json")
    if package_json is not None:
        stack = "node"
        try:
            package = json.loads(package_json)
        except json.JSONDecodeError:
            package = {}
        scripts = package.get("scripts") if isinstance(package, dict) else None
        scripts = scripts if isinstance(scripts, dict) else {}
        dependencies: set[str] = set()
        if isinstance(package, dict):
            for key in ("dependencies", "devDependencies"):
                block = package.get(key)
                if isinstance(block, dict):
                    dependencies.update(str(name) for name in block)
        if (root / "pnpm-lock.yaml").is_file():
            manager = "pnpm"
        elif (root / "yarn.lock").is_file():
            manager = "yarn"
        elif (root / "bun.lockb").is_file() or (root / "bun.lock").is_file():
            manager = "bun"
        else:
            manager = "npm"

        def first(*names: str) -> str | None:
            for name in names:
                if name in scripts:
                    return f"{manager} run {name}"
            return None

        commands["build"] = first("build", "compile")
        commands["lint"] = first("lint", "check", "biome", "eslint")
        commands["test"] = first("test", "unit", "test:unit")
        commands["e2e"] = first("test:e2e", "e2e", "playwright", "cypress")
        has_ui = bool(dependencies & {"react", "vue", "svelte", "next", "nuxt", "@angular/core", "solid-js"})
        if dependencies & {"telegraf", "grammy", "node-telegram-bot-api", "telegram"}:
            domain, integration = "telegram-bot", "gramjs"
    # In a mixed repository the first stack keeps the name and its own commands; every
    # further stack only answers what the ones before it left open.
    config_files = _python_markers(root)
    if config_files:
        if stack == "unknown":
            stack = "python"
        if any(_mentions(path, "pytest") for path in config_files) or any(
            (root / name).is_file() for name in ("conftest.py", "pytest.ini", "tests/conftest.py")
        ):
            commands["test"] = commands["test"] or "pytest"
        elif _has_unittest_layout(root) and any(
            re.search(r"(?ms)^(?:import|from) unittest\b.*^class \w+\([^)]*TestCase\b", _read_text_if_file(path) or "")
            for path in sorted((root / "tests").glob("test_*.py"))
        ):
            # File names do not name the framework. On pytest-style functions this command
            # runs zero tests and, before Python 3.12, still exits 0.
            commands["test"] = commands["test"] or "python -m unittest discover -s tests"
        if any(_mentions(path, "ruff") for path in config_files) or any(
            (root / name).is_file() for name in ("ruff.toml", ".ruff.toml")
        ):
            commands["lint"] = commands["lint"] or "ruff check ."
        elif any(_mentions(path, "flake8") for path in config_files) or (root / ".flake8").is_file():
            commands["lint"] = commands["lint"] or "flake8"
        if domain is None and any(_mentions(path, "aiogram", "python-telegram-bot", "pyrogram", "telethon") for path in config_files):
            domain, integration = "telegram-bot", "telethon"
    for name, marker, defaults in (
        ("go", "go.mod", {"build": "go build ./...", "test": "go test ./...", "lint": "go vet ./..."}),
        ("rust", "Cargo.toml", {"build": "cargo build", "test": "cargo test", "lint": "cargo clippy"}),
    ):
        if (root / marker).is_file():
            if stack == "unknown":
                stack = name
            for command, default in defaults.items():
                commands[command] = commands[command] or default
    if stack == "unknown" and (root / "Makefile").is_file():
        stack = "make"

    # A Makefile fills whatever the stacks above could not name.
    for name in PROJECT_COMMANDS:
        if commands[name] is None:
            commands[name] = _makefile_target(root, name)

    test_setup: dict[str, Any] | None = None
    if commands["test"] is None:
        suggestions = {
            "node": ("vitest", f"{manager} add -D vitest" if manager != "npm" else "npm install -D vitest"),
            "python": ("pytest", "pip install pytest"),
            "go": ("go test", None),
            "rust": ("cargo test", None),
        }
        if stack in suggestions:
            runner, install = suggestions[stack]
            test_setup = {
                "runner": runner,
                "install": install,
                "e2e": "playwright" if has_ui else None,
                "integration": integration,
            }

    docs = {
        "requirements": (root / "docs" / "REQUIREMENTS.md").is_file(),
        "prd": (root / "docs" / "prd.md").is_file(),
        "architecture": (root / "docs" / "architecture.md").is_file(),
        "design_system": (root / "docs" / "design-system.md").is_file(),
    }
    has_phases = any((root / "docs" / "plan").glob("phase-*.md")) if (root / "docs" / "plan").is_dir() else False
    has_source = stack != "unknown" or any(
        (root / name).is_dir()
        for name in (
            "src", "app", "lib", "pkg", "cmd", "internal", "server", "client",
            "packages", "services", "scripts", "tests",
        )
    )
    # Entering at a phase adopts every earlier one as pre-existing, so stop at the first
    # phase whose artifact is missing.
    entry = "DECOMPOSITION"
    for phase, artifact_exists in zip(
        PROJECT_PHASES, (docs["requirements"], docs["prd"], docs["architecture"], has_phases)
    ):
        if not artifact_exists:
            entry = phase
            break

    native_plan = (root / "docs" / "plan").is_dir() and any((root / "docs" / "plan").glob("slice-*.md"))
    candidates: list[str] = []
    if not native_plan:
        seen: set[str] = set()
        for pattern in ("*.md", "docs/*.md", "docs/plan/*.md", "docs/tasks/*.md", "specs/*.md"):
            for path in sorted(root.glob(pattern)):
                if not path.is_file() or _is_link(path):
                    continue
                name = path.name.lower()
                if name in {"readme.md", "changelog.md", "license.md"}:
                    continue
                looks_like_plan = (
                    name in {"plan.md", "roadmap.md", "todo.md", "backlog.md", "milestones.md"}
                    or any(token in name for token in ("plan", "roadmap", "slice"))
                    or path.parent.name in {"plan", "tasks"}
                )
                relative = path.relative_to(root).as_posix()
                if looks_like_plan and relative.lower() not in seen:
                    seen.add(relative.lower())
                    candidates.append(relative)
                if len(candidates) >= 12:
                    break
            if len(candidates) >= 12:
                break

    return {
        "stack": stack,
        "package_manager": manager,
        "commands": commands,
        "has_ui": has_ui,
        "domain": domain,
        "test_setup": test_setup,
        "docs": docs,
        "has_source_code": has_source,
        "has_phases": has_phases,
        "suggested_entry_phase": entry,
        "plan": {"native": native_plan, "candidates": candidates},
        "project_config": (root / PROJECT_CONFIG_FILE).is_file(),
        "adopted_from_hint": "empty" if not has_source and all(
            command is None for command in commands.values()
        ) else None,
    }


def detect_command(_args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    print(json.dumps(detect_project(root), ensure_ascii=False, indent=2))
    return 0


def _project_config_path(root: Path) -> Path:
    return root / PROJECT_CONFIG_FILE


def load_project_config(root: Path) -> dict[str, Any] | None:
    path = _project_config_path(root)
    if _is_link(path):
        raise WorkflowError(f"{PROJECT_CONFIG_FILE} must be a regular file")
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"cannot read {PROJECT_CONFIG_FILE}: {exc}") from exc
    validate_project_config(value)
    if value.get("plan_dir") is not None:
        # Written on Windows by an earlier version; a backslash is no separator elsewhere.
        value["plan_dir"] = value["plan_dir"].replace("\\", "/")
    return value


def validate_project_config(value: Any) -> None:
    if not isinstance(value, dict):
        raise WorkflowError(f"{PROJECT_CONFIG_FILE} must contain a JSON object")
    commands = value.get("commands")
    if not isinstance(commands, dict) or set(commands) != set(PROJECT_COMMANDS):
        raise WorkflowError(f"{PROJECT_CONFIG_FILE} commands must contain exactly: " + ", ".join(PROJECT_COMMANDS))
    for name, command in commands.items():
        if command is not None:
            _validate_text(command, f"commands.{name}", maximum=500)
            if SHELL_CONTROL.search(command):
                raise WorkflowError(f"commands.{name} must be a single command without shell control operators")
    plan_dir = value.get("plan_dir")
    if plan_dir is not None:
        text = _validate_text(plan_dir, "plan_dir", maximum=255).replace(chr(92), "/")
        parts = PurePosixPath(text).parts
        if PurePosixPath(text).is_absolute() or not parts or any(
            part in {"", ".", ".."} or SAFE_PATH_COMPONENT.fullmatch(part) is None for part in parts
        ):
            raise WorkflowError("plan_dir must be a repository-relative path with safe components")
    for field in SETUP_FIELDS:
        setup = value.get(field)
        if setup is None:
            # Absent is not the same as declined: the offer has simply not been made yet.
            continue
        _validate_text(setup, field, maximum=100)
        if setup not in TEST_SETUP_VALUES and re.fullmatch(r"accepted:.*\S.*", setup) is None:
            raise WorkflowError(
                f'{field} must be "accepted:<tool>", "declined:once", or "declined:always"'
            )
    second_opinion = value.get("second_opinion")
    if second_opinion is not None:
        if not isinstance(second_opinion, dict) or set(second_opinion) != set(SECOND_OPINION_SLOTS):
            raise WorkflowError(
                f"{PROJECT_CONFIG_FILE} second_opinion must contain exactly: "
                + ", ".join(SECOND_OPINION_SLOTS)
            )
        for slot, tool in second_opinion.items():
            if tool is None:
                continue
            _validate_text(tool, f"second_opinion.{slot}", maximum=200)
            if SHELL_CONTROL.search(tool):
                raise WorkflowError(
                    f"second_opinion.{slot} must name one reviewer without shell control operators"
                )
    adopted_from = value.get("adopted_from")
    if adopted_from is not None:
        _validate_text(adopted_from, "adopted_from", maximum=32)
        if adopted_from not in ADOPTED_FROM_VALUES:
            raise WorkflowError('adopted_from must be "empty" when present')
    if value.get("adopted_at") is not None:
        _validate_timestamp(value["adopted_at"], "adopted_at")


def project_config_show(_args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    value = load_project_config(root)
    if value is None:
        print(json.dumps({"present": False, "path": PROJECT_CONFIG_FILE}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({"present": True, "path": PROJECT_CONFIG_FILE, **value}, ensure_ascii=False, indent=2))
    return 0


def project_config_init(args: argparse.Namespace) -> int:
    """Write the confirmed project description. Detection proposes; the user decides."""
    if not args.user_confirmed:
        raise WorkflowError(
            "writing the project description requires --user-confirmed after the user has seen "
            "the detected commands and corrected them"
        )
    root = _repo_root_or_error()
    path = _project_config_path(root)
    if _is_link(path):
        raise WorkflowError(f"{PROJECT_CONFIG_FILE} must be a regular file")
    if path.exists() and not args.overwrite:
        raise WorkflowError(f"{PROJECT_CONFIG_FILE} already exists; pass --overwrite to replace it")
    value: dict[str, Any] = {
        "commands": {name: getattr(args, name) for name in PROJECT_COMMANDS},
        "plan_dir": args.plan_dir.replace("\\", "/") if args.plan_dir is not None else None,
        "test_setup": args.test_setup,
        "e2e_setup": args.e2e_setup,
        "integration_test": args.integration_test,
        "adopted_from": args.adopted_from,
        "second_opinion": {
            "scope": args.second_opinion_scope,
            "review": args.second_opinion_review,
        },
        "adopted_at": utc_now(),
    }
    validate_project_config(value)
    _atomic_write(path, value)
    try:
        os.chmod(path, 0o644)
    except OSError:
        pass
    print(f"Wrote {PROJECT_CONFIG_FILE}; commit it with the project so every slice reads the same answer.")
    return 0


def _next_action(workflow: str, state: dict[str, Any]) -> tuple[str, str]:
    """Name the one command that moves this workflow, and the condition for running it.

    The command is printed exactly as the runner accepts it, because a resumed session
    runs it as printed. The condition has its own field: without it a run would take
    the command as leave to approve its own gate.
    """
    order, _, current_key = _definition(workflow)
    if workflow == "lifecycle" and state.get("awaiting_compact"):
        command = "lifecycle skip-compact --user-confirmed"
        if hooks_bundled():
            return command, (
                "only if the user decides to go on without compacting, or confirms that the session "
                "was compacted and this checkpoint is still open; compacting clears it only when "
                "the bundled hooks are trusted in /hooks"
            )
        return command, "after the user has compacted the session and confirmed it"
    current = state[current_key]
    status = state["steps"][current]["status"]
    target = f"{'--step' if workflow == 'lifecycle' else '--phase'} {current}"
    if status == "awaiting_approval":
        return f"{workflow} complete {target} --user-confirmed", (
            f"only after the user explicitly approves {current}; when they ask for more work, "
            f"run: {workflow} revise {target} --reason changes-requested --user-confirmed"
        )
    if status == "completed" and current == order[-1]:
        return f"{workflow} archive", "after the actions the user authorized are done"
    if state["steps"][current]["gate"] == "user":
        when = "after presenting the evidence to the user"
        if current == "COMPONENTS":
            when += (
                "; when the slice has no UI surface, "
                "run: lifecycle skip --step COMPONENTS --reason non-ui"
            )
        return f"{workflow} gate {target}", when
    return f"{workflow} finish {target}", "when the work of this step is done"


def _open_gate(workflow: str, state: dict[str, Any]) -> str | None:
    order, _, _ = _definition(workflow)
    for name in order:
        if state["steps"][name]["status"] == "awaiting_approval":
            return name
    return None


def print_status(workflow: str, *, all_changes: bool = False) -> int:
    root = _repo_root_or_error()
    state = load_state(root, workflow)
    if state is None:
        print(f"No active {workflow} workflow.")
        return 0
    order, _, current_key = _definition(workflow)
    print(f"{workflow}: {state[current_key]}")
    if workflow == "lifecycle":
        print(f"task: {_one_line(state['task'])}")
        if state.get("slice") is not None:
            print(f"slice: {_one_line(state['slice'])}")
        active_branch = current_branch(root)
        if active_branch == state["branch"] or state.get("finished_at"):
            print(f"branch: {_one_line(state['branch'])} (base: {_one_line(state['base_branch'])})")
        else:
            rebasing = active_branch == DETACHED_HEAD and rebasing_branch(root) == state["branch"]
            print(
                f"branch: {_one_line(state['branch'])} (active: {_one_line(active_branch)}; "
                f"{'rebase in progress' if rebasing else 'MISMATCH'}; "
                f"base: {_one_line(state['base_branch'])})"
            )
        recorded_head = state.get("head_sha")
        if recorded_head:
            active_head = head_sha(root)
            if active_head is None:
                print(f"head: {recorded_head} (active: unknown)")
            elif active_head != recorded_head:
                print(f"head: {recorded_head} (active: {active_head}; MOVED)")
            else:
                print(f"head: {recorded_head}")
        print(f"awaiting_compact: {str(state['awaiting_compact']).lower()}")
        released = [
            entry
            for entry in state.get("history", [])
            if entry.get("action") == "release-compact"
        ]
        if released:
            last = released[-1]
            # A deliberate bypass is evidence, not an absence of evidence: say it happened.
            print(f"compact_released: before {_one_line(str(last.get('name')))} at {_one_line(str(last.get('at')))}")
    else:
        print(f"project: {_one_line(state['project'])}")
        print(f"spec: {_one_line(state['spec'])}")
    gate_name = _open_gate(workflow, state)
    print(f"open_gate: {gate_name if gate_name is not None else 'none'}")
    if gate_name is not None:
        verdict, changed, detail = compare_integrity(root, state.get("integrity"))
        if verdict == "changed" and all_changes:
            print(f"integrity: CHANGED since the gate opened ({len(changed)})")
            for change in changed:
                print(f"  changed: {change}")
        elif verdict == "changed":
            print(f"integrity: CHANGED since the gate opened ({len(changed)}: {_describe_changes(changed)})")
            if len(changed) > INTEGRITY_PATH_LIMIT:
                print(f"integrity_paths: shortened; {workflow} status --all-changes lists every path")
        elif verdict == "intact":
            print("integrity: intact since the gate opened")
        else:
            print(f"integrity: {verdict} ({_one_line(detail)})")
    print(f"enforcement: {_enforcement_label()}")
    command, when = _next_action(workflow, state)
    print(f"next_action: {command}")
    print(f"next_action_when: {when}")
    for name in order:
        item = state["steps"][name]
        marker = ">" if name == state[current_key] else " "
        gate = " [GATE]" if item["gate"] == "user" else ""
        print(f"{marker} {name:<18} {item['status']}{gate}")
    return 0


def validate_command(workflow: str) -> int:
    root = _repo_root_or_error()
    state = load_state(root, workflow)
    if state is None:
        print(f"No active {workflow} workflow.")
        return 0
    print(f"{workflow} state is valid: {state_path(root, workflow)}")
    return 0


@_lock_named_workflow
def archive_workflow(workflow: str) -> int:
    root = _repo_root_or_error()
    source = state_path(root, workflow)
    state = load_state(root, workflow)
    if state is None:
        raise WorkflowError(f"no active {workflow} workflow")
    if workflow == "lifecycle":
        require_lifecycle_branch(root, state)
    order, _, current_key = _definition(workflow)
    if state[current_key] != order[-1] or state["steps"][order[-1]]["status"] != "completed":
        raise WorkflowError(f"cannot archive {workflow} before {order[-1]} is completed")
    if not state.get("finished_at"):
        raise WorkflowError(f"cannot archive {workflow} without finished_at")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = require_contained_state(
        root, root / STATE_DIR / "history" / f"{stamp}-{workflow}.json"
    )
    if destination.exists():
        raise WorkflowError(f"archive destination already exists: {destination}")
    _atomic_write(destination, state)
    source.unlink(missing_ok=True)
    print(f"Archived {workflow} receipt: {destination}")
    return 0


def git_preflight(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    problems: list[str] = []
    status = _run_git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status.returncode != 0:
        raise WorkflowError(status.stderr.strip() or "git status failed")
    changed: list[str] = []
    records = status.stdout.split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if len(record) < 4:
            raise WorkflowError("git status returned an invalid porcelain record")
        code = record[:2]
        changed.append(record[3:])
        if "R" in code or "C" in code:
            if index >= len(records) or not records[index]:
                raise WorkflowError("git status returned an incomplete rename/copy record")
            changed.append(records[index])
            index += 1
    sensitive = [path for path in changed if is_sensitive_path(path)]
    if sensitive:
        problems.append(
            "high-confidence sensitive credential or transient paths present: "
            + ", ".join(sensitive)
        )
    tracked_sensitive = [path for path in iter_tracked_paths(root) if is_sensitive_path(path)]
    if tracked_sensitive:
        problems.append(
            "high-confidence sensitive credential or transient paths are tracked: "
            + ", ".join(tracked_sensitive)
        )
    if args.require_clean and changed:
        problems.append("working tree is not clean: " + ", ".join(changed))
    branch = current_branch(root)
    if args.expected_branch and branch != args.expected_branch:
        problems.append(f"current branch is {branch!r}, expected {args.expected_branch!r}")
    operations = {
        "MERGE_HEAD": "merge",
        "CHERRY_PICK_HEAD": "cherry-pick",
        "REVERT_HEAD": "revert",
        "rebase-merge": "rebase",
        "rebase-apply": "rebase",
    }
    git_dir_result = _run_git(root, "rev-parse", "--git-dir")
    if git_dir_result.returncode == 0:
        git_dir = Path(git_dir_result.stdout.strip())
        if not git_dir.is_absolute():
            git_dir = root / git_dir
        active = sorted({label for marker, label in operations.items() if (git_dir / marker).exists()})
        if active:
            problems.append("git operation in progress: " + ", ".join(active))
    try:
        default_branch: str | None = detect_default_branch(root)
    except WorkflowError:
        default_branch = None
    result = {
        "ok": not problems,
        "root": str(root),
        "branch": branch,
        "default_branch": default_branch,
        "changed": changed,
        "problems": problems,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not problems else 2


def inspect_git(args: argparse.Namespace) -> int:
    root = _repo_root_or_error()
    if args.inspect_command == "git-status":
        command = ("status", "--short", "--branch", "--untracked-files=all")
    elif args.inspect_command == "git-diff":
        command_parts = [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--color=never",
        ]
        if args.staged:
            command_parts.append("--staged")
        names = _run_safe_git(root, *command_parts, "--name-only", "-z", "--")
        if names.returncode != 0:
            raise WorkflowError(names.stderr.strip() or "git diff path inspection failed")
        changed = [path for path in names.stdout.split("\0") if path]
        omitted = sorted({path for path in changed if is_sensitive_path(path)})
        for flag in ("staged", "stat", "check", "name_only", "name_status"):
            if flag != "staged" and getattr(args, flag):
                command_parts.append("--" + flag.replace("_", "-"))
        if omitted:
            # Never let a silent omission read as a complete diff: the reviewer must be
            # able to tell "nothing changed" from "the change was withheld".
            print(
                f"# TrueDev omitted {len(omitted)} sensitive path(s) from this diff: "
                + ", ".join(repr(path) for path in omitted)
            )
            if len(omitted) == len(changed):
                return 0
            if any("\ufffd" in path for path in omitted):
                # Decoding replaced the bytes that identify the file, so the exclusion
                # below would match nothing and the diff would print its contents.
                print(
                    "# TrueDev cannot render this diff: a sensitive path is not valid UTF-8 "
                    "and cannot be excluded. Read individual files with inspect file."
                )
                return 2
            # Subtracting the withheld paths keeps the command line bounded by the number
            # of omitted files instead of the size of the whole change set.
            exclusions = [f":(exclude,literal){path}" for path in omitted]
            if sum(len(item) + 1 for item in exclusions) > MAX_PATHSPEC_BYTES:
                # Refuse rather than truncate. A partially excluded diff would be exactly
                # the silent omission this notice exists to prevent, and an over-long
                # command line fails with an opaque operating-system error instead.
                print(
                    "# TrueDev cannot render this diff: excluding that many sensitive "
                    "paths would exceed the command-line limit. Narrow the change set, "
                    "or read individual files with inspect file."
                )
                return 2
            command = (*command_parts, "--", ".", *exclusions)
        else:
            command = tuple(command_parts)
    else:
        raise WorkflowError(f"unsupported inspection command: {args.inspect_command}")
    result = _run_safe_git(root, *command)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.returncode != 0:
        if (
            args.inspect_command == "git-diff"
            and getattr(args, "check", False)
            and result.stdout
        ):
            # `git diff --check` reports whitespace findings through a non-zero status
            # while printing them. That is evidence for the gate, not a failure of the
            # inspection itself; a real failure produces no findings on stdout.
            return 2
        raise WorkflowError(result.stderr.strip() or f"git {command[0]} inspection failed")
    return 0


def inspect_file(args: argparse.Namespace) -> int:
    root = _repo_root_or_error().resolve()
    raw_path = _validate_text(args.path, "inspect path", maximum=4096).replace("\\", "/")
    if Path(raw_path).is_absolute() or ":" in raw_path or any(char in raw_path for char in "*?[]"):
        raise WorkflowError("inspect path must be a literal repository-relative path")
    candidate = root / raw_path
    try:
        resolved = candidate.resolve(strict=True)
        relative = resolved.relative_to(root).as_posix()
    except (OSError, ValueError) as exc:
        raise WorkflowError("inspect path must resolve to a file inside the repository") from exc
    cursor = root
    for part in Path(raw_path).parts:
        cursor /= part
        if cursor.is_symlink():
            raise WorkflowError("inspect path must not contain symlinks")
    if is_sensitive_path(relative):
        raise WorkflowError(f"refusing to inspect a sensitive path: {relative}")
    if not resolved.is_file():
        raise WorkflowError(f"inspect path is not a regular file: {relative}")
    try:
        raw = resolved.read_bytes()
        if len(raw) > MAX_INSPECT_FILE_BYTES:
            raise WorkflowError(f"inspect file exceeds {MAX_INSPECT_FILE_BYTES} bytes")
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise WorkflowError(f"cannot inspect {relative} as UTF-8: {exc}") from exc
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def _read_hook_payload() -> dict[str, Any]:
    # Codex sends UTF-8 JSON. Read bytes: text-mode stdin decodes with the console
    # code page on Windows (cp1251 and the like) and garbles every non-ASCII payload.
    stream = getattr(sys.stdin, "buffer", None)
    if stream is not None:
        data = stream.read(MAX_HOOK_BYTES + 1)
    else:
        data = sys.stdin.read(MAX_HOOK_BYTES + 1).encode("utf-8")
    if len(data) > MAX_HOOK_BYTES:
        raise WorkflowError(f"hook input exceeds {MAX_HOOK_BYTES} bytes")
    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkflowError(f"hook input is not UTF-8: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WorkflowError(f"invalid hook input: {exc}") from exc
    if not isinstance(payload, dict):
        raise WorkflowError("hook input must be an object")
    return payload


def _validate_hook_payload(payload: Mapping[str, Any], event: str) -> None:
    cwd = payload.get("cwd")
    if cwd is not None:
        _validate_text(cwd, "hook input cwd", maximum=32768)
    if event == "pre-tool":
        _validate_text(payload.get("tool_name"), "hook input tool_name", maximum=255)
        if not isinstance(payload.get("tool_input"), dict):
            raise WorkflowError("hook input tool_input must be an object")
    elif event == "session-start":
        source = payload.get("source")
        if source is not None:
            _validate_text(source, "hook input source", maximum=255)
    elif event == "stop":
        active = payload.get("stop_hook_active")
        if active is not None and not isinstance(active, bool):
            raise WorkflowError("hook input stop_hook_active must be boolean")


def _has_workflow_state(root: Path | None) -> bool:
    if root is None:
        return False
    return any(
        _state_is_present(path)
        for path in (state_path(root, "project-init"), state_path(root, "lifecycle"))
    )


def _hook_context(event: str) -> tuple[dict[str, Any] | None, Path | None]:
    """Read only enough input to preserve no-state inertness before strict validation."""
    try:
        payload = _read_hook_payload()
    except WorkflowError:
        root = find_repo_root(Path.cwd())
        if not _has_workflow_state(root):
            return None, root
        raise
    cwd = payload.get("cwd")
    root = find_repo_root(cwd if isinstance(cwd, str) and cwd.strip() else Path.cwd())
    if not _has_workflow_state(root):
        return payload, root
    if event == "stop" and payload.get("stop_hook_active") is True:
        # The turn was already continued once by this hook. Re-validating a payload
        # the host keeps sending would block the turn forever.
        return payload, root
    _validate_hook_payload(payload, event)
    return payload, root


def _emit(value: Mapping[str, Any]) -> int:
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    return 0


def _deny(reason: str) -> int:
    return _emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def _is_safe_gate_command(
    payload: Mapping[str, Any], pattern: re.Pattern[str] = SAFE_RUNNER_COMMAND
) -> bool:
    """Whether this call runs the bundled runner itself, in a form that `pattern` lists."""
    if payload.get("tool_name") != "Bash":
        return False
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return False
    command = tool_input.get("command")
    if not isinstance(command, str) or SHELL_CONTROL.search(command):
        return False
    match = pattern.fullmatch(command)
    if match is None:
        return False
    runner = match.group("runner").strip("\"'")
    candidate = Path(runner)
    if not candidate.is_absolute():
        # The shell resolves a relative runner against the tool call's own working
        # directory, not against the repository root. Checking any other base would
        # approve one file while a different one executes.
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd.strip():
            return False
        try:
            candidate = Path(cwd) / candidate
        except (TypeError, ValueError):
            return False
    try:
        return candidate.resolve() == Path(__file__).resolve()
    except (OSError, ValueError):
        # A NUL byte in the path raises ValueError, not OSError.
        return False


def _state_is_present(path: Path) -> bool:
    """A broken link is tampering, not absence.

    `Path.exists()` follows the link and reports False, which used to make an
    active workflow look absent and let mutations through. Presence must be
    decided on the entry itself so the read below fails closed instead.
    """
    return path.exists() or path.is_symlink() or _is_reparse_point(path)


def _active_states(root: Path) -> list[tuple[str, dict[str, Any]]]:
    active: list[tuple[str, dict[str, Any]]] = []
    for workflow in ("project-init", "lifecycle"):
        path = state_path(root, workflow)
        if _state_is_present(path):
            state = load_state(root, workflow)
            if state is not None:
                if workflow == "lifecycle":
                    require_lifecycle_branch(root, state, during_rebase=True)
                active.append((workflow, state))
    return active


def related_roots(root: Path) -> list[Path]:
    """Other checkouts whose open gate must also cover work done from this root.

    A linked worktree is the same repository, and a nested checkout such as a
    submodule sits inside its parent's working tree. Both used to be invisible
    here, so a gate opened in one of them did not stop mutations in the others.
    """
    roots: list[Path] = []
    seen = {root.resolve()}
    # Enclosing checkouts are a pure filesystem walk, so an ordinary single checkout
    # pays nothing extra here.
    for parent in root.resolve().parents:
        if parent in seen:
            continue
        if _has_workflow_state(parent):
            seen.add(parent)
            roots.append(parent)
    submodules = _submodule_paths(root)
    for child in submodules:
        try:
            resolved = child.resolve()
        except OSError:
            continue
        # A link in place of a submodule can lead to a checkout that is not part of this one.
        if resolved in seen or root.resolve() not in resolved.parents:
            continue
        seen.add(resolved)
        if _has_workflow_state(resolved):
            roots.append(resolved)
        submodules.extend(_submodule_paths(resolved))
    if not _may_have_linked_worktrees(root):
        return roots
    listing = _run_git(root, "worktree", "list", "--porcelain")
    if listing.returncode == 0:
        for line in listing.stdout.splitlines():
            if not line.startswith("worktree "):
                continue
            try:
                candidate = Path(line[len("worktree ") :].strip()).resolve()
            except OSError:
                continue
            if candidate not in seen and candidate.is_dir():
                seen.add(candidate)
                roots.append(candidate)
    return roots


def _submodule_paths(root: Path) -> list[Path]:
    """Declared submodule checkouts, read from .gitmodules without spawning Git.

    Ancestors cover a submodule looking outward; this covers the parent looking in,
    so a gate opened inside a submodule also stops work done from the parent.
    """
    config = root / ".gitmodules"
    if not config.is_file() or _is_link(config):
        return []
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found: list[Path] = []
    for line in text.splitlines():
        key, separator, value = line.strip().partition("=")
        if not separator or key.strip().lower() != "path":
            continue
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] == '"':
            # Git quotes a path that holds a comment character such as `#`.
            value = re.sub(r"\\(.)", r"\1", value[1:-1])
        relative = PurePosixPath(value.replace(chr(92), "/"))
        if not value or relative.is_absolute():
            continue
        if any(part in {"", ".", ".."} for part in relative.parts):
            continue
        found.append(root.joinpath(*relative.parts))
    return found


def _may_have_linked_worktrees(root: Path) -> bool:
    """Avoid spawning Git for the common case of a single ordinary checkout."""
    marker = root / ".git"
    if marker.is_file():
        return True  # this checkout is itself linked: a worktree or a submodule
    return (marker / "worktrees").is_dir()


def _gate_decision(states: Sequence[tuple[str, Mapping[str, Any]]], scope: str) -> str | None:
    for workflow, state in states:
        _, _, current_key = _definition(workflow)
        current = state[current_key]
        if workflow == "lifecycle" and state.get("awaiting_compact"):
            return (
                f"TrueDev compact gate is active before {current}{scope}. "
                "Compact the Codex task and retry. If this Codex build never emits a "
                "compact event, the user can release it deliberately with: "
                "lifecycle release-compact --user-confirmed"
            )
        if state["steps"][current]["status"] == "awaiting_approval":
            return (
                f"TrueDev user gate {workflow}:{current} is awaiting explicit approval{scope}; "
                "mutations are blocked."
            )
    return None


def hook_pre_tool() -> int:
    payload, root = _hook_context("pre-tool")
    if payload is None or root is None:
        return 0
    safe_command = _is_safe_gate_command(payload)
    # Reading, recovering and abandoning have to work on an invalid state. An approval
    # moves the workflow, so it waits like any other mutation until every state is valid.
    if safe_command and not SAFE_RUNNER_COMMAND.fullmatch(payload["tool_input"]["command"])["transition"]:
        return 0
    try:
        states = _active_states(root)
    except BranchMismatchError:
        return _deny(f"TrueDev lifecycle branch mismatch: {BRANCH_MISMATCH}.")
    except WorkflowError as exc:
        if _is_safe_gate_command(payload, REBUILD_COMMAND):
            try:
                load_state(root, "lifecycle")
            except WorkflowError:
                return 0
        return _deny(f"TrueDev state is invalid, so changes are blocked: {exc}. {INVALID_STATE_EXITS}")
    if safe_command:
        return 0
    reason = _gate_decision(states, "")
    if reason is not None:
        return _deny(reason)
    for other in related_roots(root):
        try:
            other_states = _active_states(other)
        except BranchMismatchError:
            # Skipping here let a gate in a sibling worktree be bypassed by moving the
            # gated checkout to another branch. Fail closed, exactly as we do locally.
            return _deny(
                f"TrueDev lifecycle in the related checkout {other} is bound to another "
                "branch; switch back or recover it before mutating."
            )
        except WorkflowError as exc:
            return _deny(
                f"TrueDev state in a related checkout is invalid; repair or recover it: {exc}"
            )
        reason = _gate_decision(other_states, f" in the related checkout {other}")
        if reason is not None:
            return _deny(reason)
    return 0


def _safe_context(states: Sequence[tuple[str, Mapping[str, Any]]]) -> str:
    parts = ["TrueDev workflow state was schema-validated after compaction."]
    for workflow, state in states:
        _, _, current_key = _definition(workflow)
        current = state[current_key]
        status = state["steps"][current]["status"]
        compact = f"; awaiting_compact={str(state.get('awaiting_compact', False)).lower()}" if workflow == "lifecycle" else ""
        slice_ref = f"; slice={state['slice']}" if workflow == "lifecycle" and state.get("slice") else ""
        parts.append(f"{workflow}: current={current}; status={status}{compact}{slice_ref}.")
    parts.append("Use the bundled status command for details. Never infer user approval from this context.")
    return " ".join(parts)


def _version_tuple(value: Any) -> tuple[int, ...] | None:
    """Compare versions as numbers. A version we cannot parse is not a newer one."""
    if not isinstance(value, str) or not value:
        return None
    parts = value.split(".")
    if len(parts) > 4:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part.isdigit() or len(part) > 6:
            return None
        numbers.append(int(part))
    return tuple(numbers)


def _manifest_version(path: Path) -> str | None:
    try:
        if _is_link(path) or not path.is_file() or path.stat().st_size > 64 * 1024:
            return None
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict) or manifest.get("name") != PLUGIN_NAME:
        return None
    version = manifest.get("version")
    return version if isinstance(version, str) else None


def _installed_manifest_version() -> str | None:
    root = os.environ.get("PLUGIN_ROOT", "")
    if not root or not os.path.isabs(root):
        return None
    return _manifest_version(Path(root) / ".codex-plugin" / "plugin.json")


def _marketplace_manifest_version() -> str | None:
    """The clone on disk. Only as fresh as the user's last marketplace update, so a hint."""
    home = _home_boundary()
    codex_home = os.environ.get("CODEX_HOME")
    roots = []
    if codex_home and os.path.isabs(codex_home):
        roots.append(Path(codex_home))
    if home is not None:
        roots.append(home / ".codex")
    for base in roots:
        for pattern in (
            "plugins/marketplaces/*/.codex-plugin/plugin.json",
            ".tmp/marketplaces/*/.codex-plugin/plugin.json",
        ):
            try:
                candidates = sorted(base.glob(pattern))[:20]
            except OSError:
                continue
            for candidate in candidates:
                version = _manifest_version(candidate)
                if version is not None:
                    return version
    return None


def _published_manifest_version() -> str | None:
    """Opt-in only. Reaching the network is a promise this plugin does not make by default."""
    if os.environ.get(UPDATE_CHECK_ENV) != "network":
        return None
    try:
        import urllib.request

        with urllib.request.urlopen(UPDATE_MANIFEST_URL, timeout=3) as response:
            payload = response.read(64 * 1024)
        manifest = json.loads(payload.decode("utf-8"))
    except Exception:
        # A version notice must never be able to break a session.
        return None
    if not isinstance(manifest, dict) or manifest.get("name") != PLUGIN_NAME:
        return None
    version = manifest.get("version")
    return version if isinstance(version, str) else None


def _update_stamp_path() -> Path | None:
    home = _home_boundary()
    if home is None:
        return None
    return home / ".cache" / "truedev-workflow" / "update-check"


def _update_check_is_due(now: float) -> bool:
    """Throttle to once a day. Losing the stamp costs one extra check, nothing more."""
    stamp = _update_stamp_path()
    if stamp is None:
        return False
    if _is_link(stamp):
        # Writing through a link is how a stamp turns into a file clobber.
        return False
    try:
        if stamp.is_file():
            last = float(stamp.read_text(encoding="utf-8").strip() or 0)
            if now - last < UPDATE_CHECK_INTERVAL_SECONDS:
                return False
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(f"{int(now)}\n", encoding="utf-8")
    except (OSError, UnicodeError, ValueError):
        return False
    return True


def available_update(now: float | None = None) -> tuple[str, str] | None:
    """Return (installed, newer) when a newer version is published, else None."""
    if os.environ.get(UPDATE_CHECK_ENV) == "off":
        return None
    installed = _installed_manifest_version()
    current = _version_tuple(installed)
    if installed is None or current is None:
        return None
    if not _update_check_is_due(time.time() if now is None else now):
        return None
    newest = installed
    newest_tuple = current
    for candidate in (_marketplace_manifest_version(), _published_manifest_version()):
        parsed = _version_tuple(candidate)
        if parsed is not None and parsed > newest_tuple:
            newest, newest_tuple = candidate, parsed  # type: ignore[assignment]
    return None if newest_tuple == current else (installed, newest)


def hook_session_update_notice() -> int:
    try:
        found = available_update()
    except Exception:
        return 0
    if found is None:
        return 0
    installed, newer = found
    return _emit(
        {
            "systemMessage": (
                f"TrueDev Workflow {newer} is available; {installed} is installed. "
                f"Update: {UPDATE_COMMAND}."
            ),
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": (
                    f"PLUGIN UPDATE AVAILABLE: truedev-workflow {installed} is installed and "
                    f"{newer} is published. If the user asks, the update path is: {UPDATE_COMMAND}. "
                    "Do not run it yourself: updating a plugin runs new code on their machine, "
                    "and that is their decision."
                ),
            },
        }
    )


def hook_session_start() -> int:
    payload, root = _hook_context("session-start")
    if payload is None or root is None:
        return 0
    source = payload.get("source")
    if source in {"startup", "resume"}:
        # No state is read here: a stale install is worth one line, not a gate.
        return hook_session_update_notice()
    if source != "compact":
        return 0
    try:
        states = _active_states(root)
        refreshed: list[tuple[str, dict[str, Any]]] = []
        for workflow, state in states:
            if workflow == "lifecycle" and state.get("awaiting_compact"):
                with workflow_lock(root, workflow):
                    locked_state = load_state(root, workflow)
                    if locked_state is None:
                        continue
                    require_lifecycle_branch(root, locked_state, during_rebase=True)
                    if locked_state.get("awaiting_compact"):
                        locked_state["awaiting_compact"] = False
                        _history(locked_state, "compact", locked_state["current_step"], "codex-host")
                        save_state(root, workflow, locked_state)
                    state = locked_state
            refreshed.append((workflow, state))
        states = refreshed
    except BranchMismatchError:
        return _emit(
            {
                "continue": False,
                "stopReason": f"TrueDev lifecycle branch mismatch after compaction: {BRANCH_MISMATCH}.",
                "systemMessage": "TrueDev workflow is paused until the branch is switched back or recovered.",
            }
        )
    except WorkflowError as exc:
        return _emit(
            {
                "continue": False,
                "stopReason": f"TrueDev state validation failed after compaction: {exc}",
                "systemMessage": "TrueDev workflow is paused until its state is repaired.",
            }
        )
    if not states:
        return 0
    return _emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": _safe_context(states),
            }
        }
    )


def hook_stop() -> int:
    payload, root = _hook_context("stop")
    if payload is None or root is None:
        return 0
    if payload.get("stop_hook_active") is True:
        return 0
    try:
        states = _active_states(root)
    except BranchMismatchError:
        return _emit(
            {
                "decision": "block",
                "reason": f"TrueDev lifecycle branch mismatch at the end of the turn: {BRANCH_MISMATCH}.",
            }
        )
    except WorkflowError as exc:
        return _emit(
            {
                "decision": "block",
                "reason": f"TrueDev state is invalid at the end of the turn: {exc}. {INVALID_STATE_EXITS}",
            }
        )
    for workflow, state in states:
        _, _, current_key = _definition(workflow)
        current = state[current_key]
        if workflow == "lifecycle" and state.get("awaiting_compact"):
            return _emit(
                {
                    "decision": "block",
                    "reason": (
                        f"TrueDev compact gate is active before {current}. Ask the user to "
                        "compact the task, or to release the gate deliberately with "
                        "lifecycle release-compact --user-confirmed if this build emits no "
                        "compact event."
                    ),
                }
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    lifecycle = sub.add_parser("lifecycle")
    lifecycle_sub = lifecycle.add_subparsers(dest="lifecycle_command", required=True)
    start = lifecycle_sub.add_parser("start")
    start.add_argument("--task", required=True)
    start.add_argument("--slice")
    start.add_argument("--base")
    start.set_defaults(func=lifecycle_start)
    for name, action in (("gate", "gate"), ("finish", "finish"), ("approve", "approve"), ("complete", "approve"), ("revise", "revise")):
        item = lifecycle_sub.add_parser(name)
        item.add_argument("--step", required=True, choices=LIFECYCLE_STEPS)
        if action == "approve":
            item.add_argument("--user-confirmed", action="store_true")
            item.add_argument("--accept-changes", action="store_true")
        elif action == "revise":
            item.add_argument("--reason", required=True, choices=REVISE_REASONS)
            item.add_argument("--user-confirmed", action="store_true")
        item.set_defaults(
            func=lambda args, action=action: _transition(
                "lifecycle",
                action,
                args.step,
                user_confirmed=getattr(args, "user_confirmed", False),
                accept_changes=getattr(args, "accept_changes", False),
                reason=getattr(args, "reason", None),
            )
        )
    skip = lifecycle_sub.add_parser("skip")
    skip.add_argument("--step", required=True, choices=("COMPONENTS",))
    skip.add_argument("--reason", required=True, choices=("non-ui",))
    skip.set_defaults(func=lifecycle_skip_components)
    recover = lifecycle_sub.add_parser("recover")
    recover_mode = recover.add_mutually_exclusive_group()
    recover_mode.add_argument("--accept-current-branch", action="store_true")
    recover_mode.add_argument("--rebuild", action="store_true")
    recover.add_argument("--task")
    recover.add_argument("--slice")
    recover.add_argument("--base")
    recover.add_argument("--user-confirmed", action="store_true")
    recover.set_defaults(
        func=lambda args: rebuild_lifecycle(args)
        if args.rebuild
        else recover_lifecycle_branch(
            accept_current_branch=args.accept_current_branch, user_confirmed=args.user_confirmed
        )
    )
    # Two names, one implementation and one receipt: "skip-compact" is what the docs and
    # the status line call it, "release-compact" is what earlier versions accepted.
    for compact_name in ("release-compact", "skip-compact"):
        release_compact = lifecycle_sub.add_parser(compact_name)
        release_compact.add_argument("--user-confirmed", action="store_true")
        release_compact.set_defaults(
            func=lambda args: release_compact_gate(user_confirmed=args.user_confirmed)
        )
    abandon = lifecycle_sub.add_parser("abandon")
    abandon.add_argument("--user-confirmed", action="store_true")
    abandon.set_defaults(func=lambda args: abandon_workflow("lifecycle", user_confirmed=args.user_confirmed))
    lifecycle_status = lifecycle_sub.add_parser("status")
    lifecycle_status.add_argument("--all-changes", action="store_true")
    lifecycle_status.set_defaults(
        func=lambda args: print_status("lifecycle", all_changes=args.all_changes)
    )
    lifecycle_sub.add_parser("validate").set_defaults(func=lambda _args: validate_command("lifecycle"))
    lifecycle_sub.add_parser("archive").set_defaults(func=lambda _args: archive_workflow("lifecycle"))

    project = sub.add_parser("project-init")
    project_sub = project.add_subparsers(dest="project_command", required=True)
    project_start_parser = project_sub.add_parser("start")
    project_start_parser.add_argument("--project", required=True)
    project_start_parser.add_argument("--spec", required=True)
    project_start_parser.add_argument("--from", dest="from_phase", choices=PROJECT_PHASES[:-1])
    project_start_parser.add_argument("--user-confirmed", action="store_true")
    project_start_parser.set_defaults(func=project_start)
    for name, action in (("gate", "gate"), ("finish", "finish"), ("approve", "approve"), ("complete", "approve"), ("revise", "revise")):
        item = project_sub.add_parser(name)
        item.add_argument("--phase", required=True, choices=PROJECT_PHASES)
        if action == "approve":
            item.add_argument("--user-confirmed", action="store_true")
            item.add_argument("--accept-changes", action="store_true")
        elif action == "revise":
            item.add_argument("--reason", required=True, choices=REVISE_REASONS)
            item.add_argument("--user-confirmed", action="store_true")
        item.set_defaults(
            func=lambda args, action=action: _transition(
                "project-init",
                action,
                args.phase,
                user_confirmed=getattr(args, "user_confirmed", False),
                accept_changes=getattr(args, "accept_changes", False),
                reason=getattr(args, "reason", None),
            )
        )
    project_status = project_sub.add_parser("status")
    project_status.add_argument("--all-changes", action="store_true")
    project_status.set_defaults(
        func=lambda args: print_status("project-init", all_changes=args.all_changes)
    )
    project_sub.add_parser("validate").set_defaults(func=lambda _args: validate_command("project-init"))
    project_sub.add_parser("archive").set_defaults(func=lambda _args: archive_workflow("project-init"))
    project_abandon = project_sub.add_parser("abandon")
    project_abandon.add_argument("--user-confirmed", action="store_true")
    project_abandon.set_defaults(
        func=lambda args: abandon_workflow("project-init", user_confirmed=args.user_confirmed)
    )
    slice_validation = project_sub.add_parser("validate-slices")
    slice_validation.add_argument("--plan-dir")
    slice_validation.set_defaults(func=validate_slices)
    slice_next = project_sub.add_parser("next-slice")
    slice_next.add_argument("--plan-dir")
    slice_next.set_defaults(func=next_slice)

    sub.add_parser("detect").set_defaults(func=detect_command)
    config = sub.add_parser("project-config")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("show").set_defaults(func=project_config_show)
    config_init = config_sub.add_parser("init")
    for name in PROJECT_COMMANDS:
        config_init.add_argument(f"--{name}")
    config_init.add_argument("--plan-dir")
    config_init.add_argument("--test-setup")
    config_init.add_argument("--e2e-setup")
    config_init.add_argument("--integration-test")
    config_init.add_argument("--adopted-from", choices=sorted(ADOPTED_FROM_VALUES))
    config_init.add_argument("--second-opinion-scope")
    config_init.add_argument("--second-opinion-review")
    config_init.add_argument("--overwrite", action="store_true")
    config_init.add_argument("--user-confirmed", action="store_true")
    config_init.set_defaults(func=project_config_init)

    preflight = sub.add_parser("git-preflight")
    preflight.add_argument("--require-clean", action="store_true")
    preflight.add_argument("--expected-branch")
    preflight.set_defaults(func=git_preflight)

    inspect = sub.add_parser("inspect")
    inspect_sub = inspect.add_subparsers(dest="inspect_command", required=True)
    inspect_sub.add_parser("git-status").set_defaults(func=inspect_git)
    inspect_diff = inspect_sub.add_parser("git-diff")
    inspect_diff.add_argument("--staged", action="store_true")
    inspect_diff.add_argument("--stat", action="store_true")
    inspect_diff.add_argument("--check", action="store_true")
    inspect_diff.add_argument("--name-only", action="store_true")
    inspect_diff.add_argument("--name-status", action="store_true")
    inspect_diff.set_defaults(func=inspect_git)
    inspect_file_parser = inspect_sub.add_parser("file")
    inspect_file_parser.add_argument("--path", required=True)
    inspect_file_parser.set_defaults(func=inspect_file)

    hook = sub.add_parser("hook")
    hook_sub = hook.add_subparsers(dest="hook_command", required=True)
    hook_sub.add_parser("pre-tool").set_defaults(func=lambda _args: hook_pre_tool())
    hook_sub.add_parser("session-start").set_defaults(func=lambda _args: hook_session_start())
    hook_sub.add_parser("stop").set_defaults(func=lambda _args: hook_stop())
    return parser


def use_utf8_output() -> None:
    """Emit UTF-8 regardless of the console code page.

    Output carries repository-controlled text: branch names, task text, and file
    names. On a Windows ANSI code page any character outside it turned every
    status, preflight, and hook emission into an unhandled UnicodeEncodeError.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    # Windows looks for a program in the current directory first, which for a hook is the
    # repository under review. With this set it runs the installed Git, not a git.exe there.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except WorkflowError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        if args.command != "hook":
            raise
        print(f"ERROR: hook failed safely: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
