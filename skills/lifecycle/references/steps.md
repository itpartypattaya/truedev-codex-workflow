# Lifecycle step playbook

Read only the active section. The runner owns state transitions; these instructions own the work and
the evidence presented to the user.

## CONTEXT_CHECK

1. Read applicable `AGENTS.md`, the selected slice, repository status, and current branch.
   Read repository command configuration before selecting commands. Name every successfully read
   instruction/config file and summarize at least one material directive in past tense. If a required
   read fails, stop instead of inferring commands from conventions or the request.
2. `Start safely` in `SKILL.md` checked that the tree was clean before anything was written; do not
   repeat that check here. Run `git-preflight` and read its `changed` list. On a first run it may name
   `.gitignore` and `truedev.project.json`: this workflow wrote them, and they join the slice's commit
   paths at CLOSE. Anything else is user work; stop and agree ownership.
3. Load the project's commands with `project-config show`, having already read the repository's own
   command sources — `Makefile`, package manifest, CI configuration — and named them as evidence.
   If `show` exits 2, run `detect` and follow `The adoption dialogue` in
   `references/project-config.md`: commands first, then the unit runner if there is no test
   command, then the browser layer if the project has a UI, then the integration layer if the
   detection named one. Each is its own question; silence is not a decline. Write the answers with
   `project-config init ... --user-confirmed` only after the user confirms. The file is a
   task-owned change like the ones in item 2. A `null` command marks an absent layer, not a
   command to invent.
4. Confirm the slice dependencies are completed and the task does not overlap unrelated work.
5. Record any unavailable validation layers. Do not treat them as passed.
6. Finish `CONTEXT_CHECK` through the runner.

## SCOPE — user gate

1. Read the slice and relevant contracts or specifications.
2. Present the intended outcome, acceptance criteria, out-of-scope items, risks, and unresolved choices.
3. Separate confirmed requirements from assumptions and recommendations.
4. Second opinion, before the gate opens: if `second_opinion.scope` in `truedev.project.json` names
   a reviewer, consult it now and present its findings as their own block beside your analysis,
   attributed. Run it before `gate`, never after — an open gate blocks subagent launches, so a
   review deferred to that point cannot happen. If the reviewer is unavailable or `null`, write
   `second opinion: not configured` in the evidence and continue. Never block on it, and never let
   its absence pass unmentioned.
5. If current or niche facts matter, verify them from primary sources and preserve citations in the
   durable artifact.
6. Open the SCOPE gate and stop. Approval must name or clearly refer to SCOPE.

## PLAN

1. Inspect the implementation surface without editing it first.
2. Produce an ordered plan with owned files, verification for each step, rollback concerns, and
   external actions that require separate authority.
3. For UI work, inventory new and existing components, tokens, states, accessibility, responsive
   behavior, and visual verification. Reuse the project's established design system.
4. For data or schema work, document migration, compatibility, rollback, and immutable-data rules.
5. Synchronize the Codex plan, finish PLAN, and ask the user to compact before implementation. The
   runner sets `awaiting_compact` and refuses every transition until it clears; the SessionStart hook
   clears it after a real compact event, once the user has trusted it. If the host never emits that
   event, the hooks are not trusted, or `status` reports that this edition bundles no hooks, ask the
   user to compact and require their explicit confirmation before
   `lifecycle skip-compact --user-confirmed`.

## COMPONENTS — user gate

For UI work, implement or update shared components and their repository-native visual examples or
tests before page integration. Cover relevant loading, empty, populated, error, disabled, and
read-only states plus keyboard and screen-reader behavior. Present render or test evidence.

For non-UI work, document the evidence that no component surface exists, then run
`lifecycle skip --step COMPONENTS --reason non-ui`. This records an explicit not-applicable receipt;
do not open an empty user gate.

Open the COMPONENTS gate and stop.

## IMPLEMENT

1. Work through the approved plan in small, reviewable changes.
2. For a defect, reproduce it and identify the root cause before editing; make the regression test fail
   first, then apply the smallest fix. Avoid unrelated refactoring.
3. Preserve user-owned changes and agreed file ownership.
4. Run focused checks after each meaningful unit rather than waiting for the end.
5. If scope must change, stop and return to a user decision; do not silently expand it.
6. Finish IMPLEMENT only after the implementation checks available in the repository pass.

## TEST

1. Add or update tests in the project's existing frameworks.
2. Cover the business logic and regressions introduced by the slice. Add integration or E2E coverage
   only where that layer exists and materially protects the behavior.
3. Run the narrow tests first, then the repository's broader relevant suite, using `commands.test`
   and `commands.e2e` from `truedev.project.json`. A `null` command means that layer was skipped;
   say so rather than substituting another command. When a layer was accepted but its command is
   still empty, installing it is part of this slice: `test_setup` for the unit runner, `e2e_setup`
   for the browser layer, `integration_test` for a real-client layer. Install one layer at a time,
   fill in the matching command, and keep credentials in the environment — never in the repository.
   An integration layer needing real credentials does not run in CI by default; say that when you
   report the evidence.
4. If a layer was declined `once` and this slice adds real logic, the offer stands again — make it
   once, and record the answer. `declined:always` is never raised again.
5. Record commands, outcomes, and unavailable layers. Finish TEST when evidence is reproducible.

## VERIFY — user gate

1. Run the `commands.build` and `commands.lint` entries from `truedev.project.json`, plus any
   formatting, type, migration, or packaging checks relevant to the task. A `null` entry means that
   check does not exist here; report it as not run instead of guessing a command.
2. Summarize automated TEST evidence and provide a short user-facing manual verification checklist.
3. State exactly what was not executed and why.
4. Open the VERIFY gate and wait for the user's manual-test result or explicit acceptance of the
   documented limitation. When the manual check fails, run
   `lifecycle revise --step VERIFY --reason check-failed --user-confirmed`, fix the cause, rerun the
   affected checks, and open the gate again.

## REVIEW — user gate

1. Inspect the complete task diff before staging anything. When `inspect git-diff` prints
   `# TrueDev omitted N sensitive path(s)`, the diff you just read is short by exactly those files.
   Name them in the review, state that their contents were not shown, and treat each one as an
   unreviewed change rather than an absent one.
2. Scan for secrets, transient state, generated noise, and unrelated files.
3. Review correctness, authorization, data integrity, concurrency, error handling, observability,
   performance, compatibility, and test gaps.
4. Second opinion, before the gate opens: if `second_opinion.review` in `truedev.project.json`
   names a reviewer, run it over the same diff and present its findings as their own attributed
   block. Run it before `gate`, never after — an open gate blocks subagent launches, so a review
   deferred to that point cannot happen. If the reviewer is unavailable or `null`, write
   `second opinion: not configured` in the evidence and continue.
5. Report findings as P0/P1/P2 with exact files and evidence, saying which review each came from.
   Do not hide findings because tests pass.
6. Map every approved acceptance criterion before opening the gate:

   | Criterion | Evidence | Gap |
   | --- | --- | --- |
   | `<criterion>` | `<command/result, test, diff, or artifact>` | `none` or `<unresolved work>` |

   Use `none` only when current evidence directly proves the criterion. Turn unresolved gaps into
   findings or explicit limitations; do not treat the matrix itself as evidence.
7. Open the REVIEW gate. Apply fixes only after the user selects or approves them: run
   `lifecycle revise --step REVIEW --reason changes-requested --user-confirmed`, make the fixes, rerun
   relevant verification, update the matrix, and open the gate again.

## DOCUMENT

Update durable repository documentation only when behavior, commands, architecture, or operational
contracts changed. Prefer `AGENTS.md` for Codex repository instructions. Do not write personal/global
memory unless the user explicitly asks. Finish DOCUMENT after docs and implementation agree.

## CLOSE — user gate

1. Run the final relevant checks and `git-preflight`.
2. Show the exact intended commit paths and any proposed push/PR/merge action. Name the slice file
   among the paths: its header changes from `Status: pending` to `Status: completed` in that commit.
3. Do not stage all files. Do not push, create or merge a PR, delete a branch, or clean a worktree
   without authority for that action.
4. Open CLOSE and wait for explicit approval. While the gate is open every repository change is
   blocked, including `git add`, `git commit`, and `git push`, so no close action can run yet.
5. Once the user approves, record it first with `lifecycle approve --step CLOSE --user-confirmed`. That
   transition completes the lifecycle and unblocks the tools, and it is the only order in which the
   authorized close actions can actually run.
6. Change only this slice's header from `Status: pending` to `Status: completed`, before the commit, so
   that the next slice starts from a clean tree. Individual task checkboxes may be updated earlier,
   but the slice header changes only after CLOSE.
7. Then perform exactly the actions the user authorized. When the authorized actions are done, run
   `lifecycle archive`. It works from any branch, so a merge that ends on the base branch is fine.
8. Approval covers the actions named at the gate and nothing else. If something new comes up after
   the transition, stop and ask again rather than treating the completed lifecycle as open
   authority.
