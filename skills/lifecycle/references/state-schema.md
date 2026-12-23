# Lifecycle state contract

Active state lives at `<repo>/.truedev-workflow/lifecycle.json`. It is transient and must be ignored
by Git. Completed receipts are archived under `.truedev-workflow/history/`.

The Python runner is the only supported writer. It serializes each read-modify-write transition with
an OS advisory lock and validates these invariants before every atomic replace:

- `schema_version` is currently `4` and `workflow` is `lifecycle`.
- The step set and order are fixed.
- All steps before `current_step` are completed; all later steps are pending.
- A user gate may be `awaiting_approval`; an automatic step may not.
- A completed user gate has an ISO-8601 UTC `approved_at` timestamp and exactly one matching,
  ordered approval receipt after its gate receipt.
- A gate the user sends back with `revise --reason <REASON> --user-confirmed` returns to `in_progress`
  and leaves a `revise` receipt with actor `user-explicit` and one of the fixed reasons
  `changes-requested`, `check-failed`, or `evidence-changed`. Its integrity snapshot is dropped, the
  completed steps keep their approvals, and the step needs a new gate and approval.
- `COMPONENTS` alone may complete with `outcome: not_applicable` and one deterministic skip receipt
  when the work has no UI surface.
- In `project-init` only, phases before the confirmed entry phase may complete with
  `outcome: pre_existing` and one `adopt` receipt each, recorded with actor `user-explicit`.
  Adopted phases must form an unbroken prefix, may never include `FINALIZE`, and carry no approval
  receipt: they record that the user vouched for existing artifacts, not that this workflow
  reviewed them.
- Lifecycle transitions and mutation hooks require the active Git branch to match the branch recorded
  at workflow start. Status remains readable and labels a mismatch for recovery. The placeholders
  `(detached)` and `(git-unavailable)` identify no commit, so they can never be recorded by recovery
  and never satisfy the branch guard; a workflow already bound to one stays blocked until it is
  recovered onto a named branch or abandoned. While a rebase of the recorded branch is unfinished,
  hooks treat HEAD as still on that branch, so a conflict can be resolved; transitions wait until the
  rebase ends. After `finished_at` is set the branch is no longer checked.
- `awaiting_compact` is boolean and is cleared by a validated compact-session hook or an explicit
  `skip-compact --user-confirmed` receipt when the host event is unavailable. That receipt is kept
  and `status` prints it, so a deliberate bypass stays visible for the rest of the run.
- `integrity` exists only while the current user gate awaits approval. It records `step`, `head`,
  `tree` (a Git tree id for every non-ignored file, hashed through a temporary index so the user's
  index is untouched), and `taken_at`; when the tree could not be hashed it records `error` instead
  of `tree`. Approval recomputes it: a difference is refused unless the user accepts it, which adds
  an `accept-changes` receipt; an unavailable or missing snapshot adds `integrity-unchecked`. Both
  editions run this check, and it is the only one in the edition that bundles no hooks.
- History contains transition metadata, not free-form prompts or repository content.
- Stored text contains no line breaks, so a status field cannot fabricate another one.
- `head_sha` records the commit the workflow started from. It never blocks a transition; `status`
  marks it `MOVED` when the branch name still matches but the commit no longer does.
- The state directory must be a real directory inside the repository; a symlink or junction in
  that path fails closed.
- The non-Git fallback that looks for a standalone state root stops at your home directory, so a
  forgotten `.truedev-workflow/` high in the tree cannot capture unrelated directories below it.

Hooks first recognize validated `.git` directory/worktree markers, then ask Git only for unusual
layouts before considering a standalone state root. This avoids a Git subprocess on every normal
hook call and prevents a nested `.truedev-workflow/` directory from shadowing the repository. If Git
metadata disappears, status and explicitly confirmed recovery or abandonment remain available with
the `(git-unavailable)` sentinel; the advisory lock becomes unavailable, but writes remain atomic.
If the state file
exists but is malformed or violates an invariant, mutating tool calls are denied until the state is
recovered or explicitly abandoned. When the unreadable file is `lifecycle.json`, the hook lets
`recover --rebuild` through as well; a denial names the invalid field and never quotes its value.
`abandon --user-confirmed` archives the original bytes before
removing active state; it never synthesizes approval history. If no state file exists, the plugin is inert.

Session restoration injects only a small allowlisted summary: workflow name, current enum, status,
validated repository-relative `<plan-dir>/slice-*.md` reference, and compact flag. Every plan-directory
component is restricted to ASCII letters, digits, `.`, `_`, and `-`. Task text and arbitrary state
values are never promoted into developer context.

`truedev.project.json` is not state. It is a normal committed file holding the project's own
build, lint, test, and E2E commands, written only after the user confirms them; see
`project-config.md`.

The state and hooks are workflow guardrails. They do not replace repository permissions, sandboxing,
code review, protected branches, CI, or provider-side authorization.
