---
name: lifecycle
description: Run a planned software slice or scoped bug fix through safe context checking, scope approval, planning, implementation, testing, verification, review, documentation, and closeout. Use whenever the user asks to start or continue a feature lifecycle, implement the next slice, fix a bug within an active delivery workflow, check workflow status, resume after compaction, or enforce approval gates during a long Codex coding task. Do not use for a one-off explanation or read-only review that is not part of an active delivery workflow.
---

# TrueDev Lifecycle

Deliver one vertical slice at a time while keeping scope, approvals, and repository state explicit.
The workflow state is durable, but hooks are guardrails rather than a security boundary. Never claim
that a gate is impossible to bypass.

## Requirements

Require Git and Python 3.9 or newer. Treat installed Codex hooks as optional, user-trusted
guardrails.

## Locate the bundled runner

Let `<SKILL_DIR>` be the directory containing this `SKILL.md`; its grandparent is `<PLUGIN_ROOT>`.
`<RUNNER>` is the first of these that exists:

```text
<SKILL_DIR>/scripts/truedev_workflow.py
<PLUGIN_ROOT>/scripts/truedev_workflow.py
```

Use `python3` on macOS/Linux and `python` on Windows. Do not edit state JSON directly. The runner
validates transitions, writes atomically, and resolves the repository root from nested directories.
Resolve all `references/...` paths relative to `<SKILL_DIR>`, never relative to the plugin root or
the user's repository.

## Route the request

- **status or no explicit action:** run `lifecycle status`, report the table, and make no changes.
- **start `<task>`:** initialize a lifecycle after the repository preflight.
- **next:** ask the runner which slice is ready with
  `project-init next-slice [--plan-dir <plan-dir>]`, then follow `start` with the file it names.
  When it exits non-zero, report its `reason`, the `blocked` list, and any `unrecognized_status`
  entries, and stop. Never choose a slice by listing the directory yourself, and never skip a
  blocked dependency.
- **approve `<STEP>`:** only after the user's latest message explicitly approves that exact gate,
  run `lifecycle complete --step <STEP> --user-confirmed`.
- **approval refused because the repository changed:** the gate recorded the working tree when it
  opened. The message shortens a long list, so read `lifecycle status --all-changes`, show the user
  every path, and ask whether those changes are part of what they approve. Add `--accept-changes`
  only after they say so; otherwise leave the gate open and let them decide what to revert. Never
  revert, restage, or commit to make the check pass.
- **ambiguous response at a user gate:** do not transition. Name the gate and ask the user to approve
  it or request revisions to the presented evidence.
- **the user asks for changes at a gate, or their manual check failed:** run
  `lifecycle revise --step <STEP> --reason <REASON> --user-confirmed`, where `<REASON>` is
  `changes-requested`, `check-failed`, or `evidence-changed`. The step goes back to `in_progress`,
  the tools work again, and earlier approvals stay. Do the work inside this step, rerun the checks it
  affects, present the new evidence, and open the gate again. Never reopen a gate on your own
  initiative, and never approve one to get past it.
- **continue/resume:** validate state, then recover the task itself from durable artifacts — the
  slice file named by `status`, its acceptance criteria, and the repository documents it points to.
  A lifecycle started without `--slice` has no slice line: use the `task` line `status` prints, and
  ask the user when it does not settle the scope.
  The restored summary carries enum values only, never task text, so it tells you where you are and
  never what the work is. Then read only the current section of
  `<SKILL_DIR>/references/steps.md` and continue that step.
- **bug or failing check:** reproduce it, trace the root cause, add the smallest regression test that
  fails for that cause, then make the narrowest fix. Keep these actions inside the normal ordered steps.
- **recover after a lost state file:** when the repository still holds the work but
  `.truedev-workflow/` does not hold a usable state, `recover --rebuild --task <task>
  --user-confirmed` recreates it. Say first what will be lost: it restarts at the first step and
  every user gate comes back pending, because commits and touched files show that work happened,
  never that anyone approved it. Reconstructing approvals from artifacts would retire the remaining
  gates in silence, which is the one outcome worse than repeating them. The hooks let this command
  through only when the lifecycle state is missing or cannot be read, never to skip a readable gate.
  Quote `<task>` and keep shell characters such as `$`, `;`, and backticks out of it.
- **a rebase of the lifecycle's branch stopped on a conflict:** HEAD is detached until it ends, and the
  runner refuses every transition meanwhile. When no gate is open, resolve the conflict and run
  `git rebase --continue`, or `git rebase --abort`; do not recover or abandon the workflow for it. An
  open gate still blocks both: ask the user to finish the rebase or to request a revision.
- **recover after a branch change:** stop mutation, show the recorded and active branches, and use
  `recover --accept-current-branch --user-confirmed` only after explicit approval. Never recover
  onto detached HEAD or a repository whose Git metadata is missing; restore a named branch first, or
  offer `abandon --user-confirmed`.
- **invalid or obsolete state:** do not fabricate approvals. Offer `abandon --user-confirmed`, which
  preserves the original state in history before allowing a clean restart.
- **compact event unavailable:** explain the missing host evidence and use
  `skip-compact --user-confirmed` only after the user explicitly accepts bypassing that checkpoint.
  Never run it on your own initiative to get past a block; `status` prints the bypass afterwards.
  When `status` reports that this edition bundles no hooks, or the user has not trusted them, nothing
  observes compaction: ask the user to compact the task, and run `skip-compact --user-confirmed` once
  they confirm it is done and the checkpoint is still open.

If a runner command fails, report the error once. Do not retry by weakening validation or editing the
state file manually.

## Start safely

1. Run `<PYTHON> <RUNNER> --help` and stop if the required runner cannot start. A missing interpreter
   means hook enforcement is unavailable; do not create active state and imply gates are enforced.
2. Read the nearest applicable `AGENTS.md`, the selected slice, and the repository's own command
   sources — its `Makefile`, package manifest, and CI configuration — then run `project-config show`
   for the commands the user has already confirmed. These are reads; they change nothing. Name every
   file you actually read: the confirmed configuration replaces guessing, not reading the project.
   Record only successful reads; follow the CONTEXT_CHECK evidence rules in `references/steps.md`.
3. Run `git-preflight --require-clean`. A dirty tree may contain user work; stop and agree ownership
   instead of stashing, resetting, committing, or deleting it.
4. Only now, if `truedev.project.json` was missing, run `detect` and follow the adoption dialogue in
   `references/project-config.md` — commands, then the unit runner, then the browser and
   integration layers when detection names them — and write the answers with
   `project-config init ... --user-confirmed`. This order is not optional: the file is a task-owned
   change, and writing it before the clean-tree preflight would make that preflight fail on the
   workflow's own edit. Never write it without asking, and never fall back to a guessed stack.
5. Ensure `.truedev-workflow/` is ignored by Git. If it is missing, add the narrow ignore rule as a
   task-owned change; never start with tracked or potentially committable state.
6. Detect the default branch only from a valid `origin/HEAD`. If Git cannot identify it
   authoritatively, obtain an explicit `--base` from the user; never infer `main`, `master`, or the
   current branch, and do not pull automatically.
7. For implementation work, create a dedicated local branch or worktree only when this is within the
   user's request. Never switch branches across unrelated user changes.
8. Run:

```text
python3 <RUNNER> lifecycle start --task "<task>" --slice "<plan-dir>/slice-NNN-name.md"
```

`--slice` is a repository-relative path. It may use the default `docs/plan/` directory or the same
custom plan directory recorded as `plan_dir` in `truedev.project.json`. Each directory component
must contain only ASCII letters, digits, `.`, `_`, or `-`, because this validated reference is restored
after context compaction.

9. Keep Codex's task plan synchronized with the current workflow step when a plan tool is available.

## Commands

One vocabulary, used in this file, in the README, and by the runner. `approve` and `complete`
are the same command; so are `release-compact` and `skip-compact`. Prefer the second name of each
pair when speaking to the user — it is the one the status line prints.

| Command | What it does |
| --- | --- |
| `lifecycle start --task "<task>" --slice "<plan-dir>/slice-NNN-name.md"` | Open a lifecycle for one slice, after the preflight |
| `lifecycle status` | Where this workflow is: the step table, the open gate, the one next command, and when to run it |
| `lifecycle status --all-changes` | The same, with every path that changed since the gate opened |
| `lifecycle gate --step <STEP>` | Present the evidence and stop at a user gate |
| `lifecycle complete --step <STEP> --user-confirmed` | The user's approval of that exact gate. The only thing that clears one |
| `lifecycle revise --step <STEP> --reason <REASON> --user-confirmed` | The user wants more work before approving. Reopens the step and keeps earlier approvals |
| `lifecycle finish --step <STEP>` | Close an automatic step whose work is done |
| `lifecycle skip --step COMPONENTS --reason non-ui` | Record that the slice has no UI surface |
| `lifecycle skip-compact --user-confirmed` | The user's deliberate bypass of the compact checkpoint. Recorded, and printed by `status` afterwards |
| `lifecycle recover --accept-current-branch --user-confirmed` | Rebind a valid workflow to the branch it is actually on |
| `lifecycle recover --rebuild --task <task> --user-confirmed` | Recreate a lost or unusable state file. Restarts the step sequence; every user gate comes back pending |
| `lifecycle abandon --user-confirmed` | Archive the original state and clear the workflow |
| `lifecycle archive` | Close out an approved CLOSE and free the slot for the next slice |
| `project-init next-slice [--plan-dir <plan-dir>]` | Which slice is ready, and why the others are not |
| `detect` / `project-config show` | What the repository is, and the commands the user confirmed |

## Transition commands

Use these commands; never represent a transition by hand-editing JSON:

```text
python3 <RUNNER> lifecycle status
python3 <RUNNER> lifecycle validate
python3 <RUNNER> lifecycle finish --step <AUTO_STEP>
python3 <RUNNER> lifecycle gate --step <USER_GATE>
python3 <RUNNER> lifecycle complete --step <USER_GATE> --user-confirmed
python3 <RUNNER> lifecycle revise --step <USER_GATE> --reason <REASON> --user-confirmed
python3 <RUNNER> lifecycle skip --step COMPONENTS --reason non-ui
python3 <RUNNER> lifecycle recover --accept-current-branch --user-confirmed
python3 <RUNNER> lifecycle skip-compact --user-confirmed
python3 <RUNNER> lifecycle abandon --user-confirmed
python3 <RUNNER> lifecycle archive
```

Before `gate`, finish the work and present the evidence the user needs to decide. After `gate`, stop
mutating the repository until approval: the runner fingerprints the working tree when the gate
opens and refuses an approval of evidence that has moved since, whether or not hooks are installed.
The `enforcement:` line of `status` cannot tell whether the user has trusted the bundled hooks, so do
not present it as proof that hooks are blocking. A vague “continue” does not approve a named gate when the
decision or consequences are unclear.

`next_action` in `status` is a complete command. Run it only when the condition on the
`next_action_when` line is true; the line under an open gate is never leave to approve it.

While a gate is open, use only the runner's validation/status commands or its hardened inspection
commands. Raw shell reads and raw Git inspection remain blocked because Git helpers and PowerShell
providers can execute code or escape repository paths:

```text
python3 <RUNNER> inspect git-status
python3 <RUNNER> inspect git-diff [--staged] [--stat|--check|--name-only|--name-status]
python3 <RUNNER> inspect file --path <repository-relative-non-sensitive-file>
python3 <RUNNER> detect
python3 <RUNNER> project-config show
python3 <RUNNER> project-init next-slice [--plan-dir <plan-dir>]
```

The file inspector accepts only regular UTF-8 files inside the Git root, rejects symlinks and
high-confidence credential paths, and caps output size. Put a path with spaces, parentheses, or
brackets in quotes, or the hook refuses the command. Git-diff inspection omits those paths and
prints the list of what it withheld; treat that list as a gap in the evidence rather than as an
empty change set. Chaining, redirection, and writes remain blocked.

## Step order

`CONTEXT_CHECK → SCOPE → PLAN → COMPONENTS → IMPLEMENT → TEST → VERIFY → REVIEW → DOCUMENT → CLOSE`

Read `<SKILL_DIR>/references/steps.md` only for the active step. Read
`<SKILL_DIR>/references/state-schema.md` when diagnosing state validation or recovery, and
`<SKILL_DIR>/references/project-config.md` when adopting or reading the project's command
configuration. Keep the main context focused on the active slice.

## Universal safety rules

- Take build, lint, test, and E2E commands from `truedev.project.json` once the user has confirmed
  them; until then, discover them from repository documentation and configuration and ask. A `null`
  command means that layer does not exist in this project: say so instead of inventing one. Do not
  assume npm, Vitest, Playwright, React, Storybook, or any other stack.
- Treat existing and unrelated changes as user-owned. Stage only files owned by the current task.
- Do not automatically commit, push, create a PR, merge, delete branches, or remove worktrees. Perform
  each external or destructive action only when the user has authorized that exact class of action.
  If several such actions are bundled together or the user refuses an evidence checkpoint, stop after
  presenting the exact diff and release state. Request an explicit decision for each still-pending
  action: commit, push, PR creation or merge, and branch or worktree deletion, as applicable.
- Before any commit or push, rerun `git-preflight`, inspect the intended staged diff, and scan it for
  secrets and transient workflow files.
  At a release checkpoint, name all three checks explicitly in the evidence or requested next actions;
  showing a general diff or file list does not substitute for staged-diff review and a secret scan.
- Keep published or otherwise immutable project data immutable. Use the repository's migration and
  compatibility contracts.
- Distinguish static, unit, integration, E2E, staging, and live evidence. Never imply an unavailable
  layer passed.
- Missing optional tools reduce evidence; they do not justify invented results or weakened gates. A
  layer that is not configured — an external reviewer, an E2E suite — is reported as absent in the
  evidence, never omitted from it.
- Use subagents only when host policy and the user's request permit them. The workflow must work with
  one agent.

## Closeout

Hooks block every change while the CLOSE gate is open, so the order is fixed. When the user
explicitly approves `CLOSE`, record it first with
`lifecycle complete --step CLOSE --user-confirmed`. Then change the slice header to
`Status: completed`, so that the approved commit includes it, perform the authorized actions, and
run `lifecycle archive` last. Leaving the branch before archiving is fine: a finished lifecycle no
longer guards it. Archiving preserves the validated receipt under `.truedev-workflow/history/` and
removes the active state so `next` can begin another slice.
