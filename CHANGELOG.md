# Changelog

All notable changes to this plugin are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.3.2] — 2026-12-27

### Fixed
- The `enforcement:` line of `status` no longer says that hooks are in force because the plugin bundles
  them. Codex skips a hook until the user trusts it in `/hooks`, and again after an update, and the
  runner cannot see that decision. The line now says so. The READMEs, `SECURITY.md`, and the lifecycle
  skill no longer present it as proof.
- At the compact checkpoint `next_action_when` and the refusal no longer promise that compacting clears
  it by itself. With untrusted hooks nothing observes the compaction, so both now say when the user may
  release the checkpoint with `skip-compact`.
- The eval judge is told the conditions every run was given. The runs may only read and must not claim that
  a check ran, but the judge did not know that and failed answers for describing a step instead of carrying
  it out. A first 1.3.2 run under the old instruction scored 83.3% with the skills and 60.2% without, below
  the release threshold of 86.1%. The instruction was changed after that result, and all runs were then
  repeated from scratch. The published 1.3.2 results are not directly comparable with the 1.3.1 ones.

### Documentation
- Both READMEs say what to do when the hooks show `Failed`: Codex can drop the approval of a plugin
  installed from a Git marketplace each time it starts, and installing the release ZIP from a local
  directory avoids it.

## [1.3.1] — 2026-12-27

### Fixed
- On Python 3.9 and 3.10 the runner refused a UTC time written with `Z`, the form
  `references/project-config.md` shows for `adopted_at`, so a hand-written `truedev.project.json`
  did not load there. Files written by `project-config init` were not affected.
- The evals run without the maintainer's own instructions. Every run behind the 1.3.0 evidence, the
  judge included, carried a personal `AGENTS.md` and this repository's contributor rules, so
  "without skill" was not a plain Codex. Runs now use a separate Codex home and a project outside any
  repository. The 1.3.1 results are not directly comparable with the 1.3.0 ones.
- The benchmark counts tool calls, which it reported as 0, and publishes the warnings Codex printed.
- Local paths and account names are removed from the published eval files automatically.
- The second-opinion case asks for the SCOPE message instead of an open gate, which a read-only run
  cannot reach.
- The benchmark report no longer names `review.html`.

## [1.3.0] — 2026-12-27

### Added
- `lifecycle revise --step <STEP>` and `project-init revise --phase <PHASE>` with
  `--reason changes-requested|check-failed|evidence-changed --user-confirmed` send an open gate back to
  work. An open gate used to have two exits, approving unacceptable work or abandoning the workflow.
  Earlier approvals stay, the reason is kept in the history, and hooks let the command through.
- `status --all-changes` lists every path that changed since the gate opened. The refusal and the plain
  status stop at 20.
- `status` prints `next_action_when`, the condition for running `next_action`.

### Security
- Hooks start Python in isolated mode. `python3 -c` puts the working directory first on the import
  path, so a `subprocess.py` in the repository under review ran inside every hook and could switch the
  gate off. **The hash of every hook changes: review and trust them again through `/hooks`.**
- On Windows the runner no longer starts a `git.exe` that lies in the session's directory.
- A gate-exempt command can no longer carry a second one in an argument. PowerShell ran
  `inspect file --path (.\script.ps1)`, and ended a quoted value at a typographic quote. A value with
  parentheses, brackets, or other special characters now has to be quoted.
- A hook denial no longer repeats text from the state file, which a repository can commit.
- `inspect git-diff` no longer prints a sensitive file whose name is not valid UTF-8. The name was
  decoded with replacement characters, so the exclusion matched nothing; the diff is now refused.
- Withheld paths are printed escaped, so a file name with a line break or a terminal control
  character cannot add lines to the gate evidence.
- `secret.yaml.`, `secrets.json ` and similar names with a trailing dot or space are recognized as
  secret stores.
- Stored text may not contain the Unicode line separators U+0085, U+2028, and U+2029 either.
- An approval or a compact release is denied while any active workflow state is invalid, like every
  other mutation. Reading, recovering, and abandoning still work.
- An open gate now covers submodules of submodules and submodule paths that Git has to quote, such as
  `vendor/child#hash`. A submodule path that a link leads outside the repository is ignored. A
  broken state link in an enclosing checkout denies instead of reading as absent.
- Starting a workflow requires the ignore rules to cover the archived `.json` receipts as well.

### Fixed
- `next_action` is the exact command the runner accepts, such as `lifecycle gate --step SCOPE`. It used
  to print `gate SCOPE`, which the runner rejects, and the hook allowlist passed that form too.
- After CLOSE is approved the lifecycle no longer holds its branch: merging and switching to the base
  branch does not block the tools, and `archive` works from there.
- A rebase of the lifecycle's branch that stops on a conflict can be resolved, continued, or aborted.
  Every tool call used to be denied, `git rebase --abort` included. Open gates still block, and
  transitions wait until the rebase ends.
- `recover --rebuild` passes the hook when the lifecycle state cannot be read, and the denial names the
  commands that clear it.
- `validate-slices` reports a missing or unknown `Status`, and a name that `lifecycle start` refuses,
  such as one with spaces or non-ASCII letters.
- `plan_dir` is stored and read with `/`, so a project file written on Windows works elsewhere.
- `test_setup`, `e2e_setup`, and `integration_test` accept `accepted:<tool>` only as written.
  `not-accepted:pytest` used to pass.
- A `.git` directory the runner cannot write to is reported as such instead of a traceback.
- The skill and its playbook give one closing order that works under the hooks, and the slice's
  `Status: completed` is part of the approved commit. It used to stay uncommitted and fail the next
  slice's clean-tree check.
- A first run no longer fails its own clean-tree check on the `.gitignore` and `truedev.project.json`
  it has just written.
- The README, `README.ru.md`, and `SECURITY.md` say that nothing is blocked before a gate opens and
  that the hook looks only at the session's working directory.
- `abandon` and `recover --rebuild` accept a state file above 1 MiB. Hooks failed closed on it and
  nothing could clear it.
- `validate-slices` reports an empty entry in `Depends on: slice-001,` instead of dropping it.
- `detect` suggests an entry phase only after an unbroken run of existing artifacts. An architecture
  document without a PRD used to suggest `PLANNING` and so adopt a phase that had no artifact.
- `detect` reports `python -m unittest` only when the test files define `TestCase` classes. On
  pytest-style functions that command runs nothing and, before Python 3.12, succeeds.
- `detect` fills the commands a mixed repository leaves open from its other stacks, so a Go service
  beside a `package.json` without tests reports `go test ./...` instead of an offer to add Vitest.
- `--resume` reruns evals after a change to the eval runner itself.
- The eval runner asks for the read-only sandbox in a way Codex keeps. `--approve-for-me` also selects
  workspace-write and is applied last, so it overrode read-only wherever that sandbox is available.
- `validate_release.py --require-current-evidence` compares the code with the commit the benchmark names
  instead of trusting any clean-looking SHA under the same version. It fails, naming the files, when
  the runner, the skills, or the eval inputs changed since, uncommitted edits included, and when the
  commit is missing or not in the history of `HEAD`. A version bump alone keeps the evidence valid. It
  is a release step; ordinary CI keeps comparing the version only.
- Grading works on Python 3.9: publishing the results used an argument that `Path.write_text` gained
  in 3.10, and failed after the judge had already run.

### Documentation
- Both READMEs say that hooks see the matched tool calls, not every one, and that the archive holds
  state receipts, not the finished work.
- Both READMEs and `SECURITY.md` say which related checkouts an open gate covers, and that an
  undeclared nested repository is not one of them.
- `AGENTS.md` names the receipts of adopted and skipped gates, which carry no `approved_at`, and the
  release step.
- The lifecycle skill says how to resume a workflow that was started without a slice file.
- `SECURITY.md` says that the directory edition is not listed in the ChatGPT Plugins Directory.
  `docs/public-submission.md` records the rejection of 1.2.0, who may publish skills-only plugins, how
  to appeal, and what has to happen before another submission.

## [1.2.1] — 2026-12-06

### Fixed
- Decode the Codex hook input as UTF-8 bytes on every platform. Cyrillic tool input, working
  directories and final messages no longer crash or get misread under a Windows code page.

## [1.2.0] — 2026-10-06

### Added
- A directory edition for the ChatGPT Plugins Directory, built with
  `scripts/package_plugin.py --edition directory`. The directory does not accept lifecycle hooks,
  so this edition ships without `hooks/`, copies the runner into each skill, and gates both skills
  to Codex in `agents/openai.yaml`. The GitHub edition is unchanged and keeps its hooks.
- Gate integrity check in both editions. Opening a gate records `HEAD` and a Git tree id of every
  non-ignored file, hashed through a temporary index copy. Approval is refused if either moved,
  listing the changed paths; `--accept-changes`, given only after the user has seen them, approves
  anyway and leaves an `accept-changes` receipt. A tree that cannot be hashed is reported as
  unchecked, never as clean. This catches changes from tools that emit no hook event, at approval
  time rather than at write time. The temporary index has its assume-unchanged and skip-worktree
  bits cleared and `core.ignoreStat` overridden, because a copied index kept them and `git add -A`
  then left an edited path at its old blob.
- `status` prints an `integrity:` line for an open gate and an `enforcement:` line naming what the
  installed edition actually enforces.
- `interface.supportURL` and `extensions.com.openai.publication.release_notes` in the manifest.
- Listing category is Developer Tools. The directory's metadata check could not confirm
  Productivity for a Codex coding workflow.

### Changed
- The runner refuses every lifecycle transition, `skip` included, while the compact checkpoint is
  open. The pre-tool hook used to be the only thing holding that line, and it let runner commands
  through.
- Without hooks, `next_action` and the skills present compacting and then
  `skip-compact --user-confirmed` as the normal path rather than as a bypass.
- Skills look for the runner in their own `scripts/` directory first, then at the plugin root.
- Publisher is Anton Vaskov, the verified identity the directory will display; README, PRIVACY,
  TERMS, and the manifest say so. The long description now states users, tasks, and limitations.
- `SECURITY.md` and both READMEs no longer claim there is no network client: the opt-in update
  check of the full edition is the one request the plugin can make.

### Fixed
- A release test restored `evals/results/benchmark.json` in text mode, turning it into CRLF on
  Windows and leaving the published evidence looking modified.
- `tests/test_release.py` loaded `package_plugin` without its import path and passed only when
  another test module had set it up.

## [1.1.17] — 2026-09-02

### Added
- Both READMEs now say plainly what the four hook wirings do, what they do not enforce, and what
  the plugin costs in context: about 1,000 characters of skill descriptions, roughly 255 tokens,
  measured rather than estimated. The hooks themselves cost nothing in context — they run in the
  harness, not in the model.

### Changed
- The limits are stated rather than implied. The runner writes the state, not the model, so a step
  cannot quietly demote its own gate — but a model can still claim in prose that it ran a check it
  did not run, the pre-tool hook sees only what the host reports, and everything below the hook
  layer is instructions to a model. Anything with write access can end enforcement by deleting
  `.truedev-workflow/`, which is the intended way out rather than a hole to plug.
- Tests keep the narrative honest: the hook table has to list exactly as many rows as `hooks.json`
  has wirings, and the character count has to stay near the number the text quotes.

## [1.1.16] — 2026-09-02

### Added
- A session-start notice when a newer version is available. An install stays on the version it was
  made with until someone updates it, so a stale install is invisible unless something says so.
- `SessionStart` gains a second, anchored matcher for `startup|resume`. It reads no workflow state
  and carries no enforcement — a stale install is worth one line, not a gate.

### Changed
- The default comparison is entirely local: it reads the marketplace clone already on disk. The
  network half is opt-in through `TRUEDEV_UPDATE_CHECK=network`, because reaching out is a
  different promise from reading a file. `TRUEDEV_UPDATE_CHECK=off` disables both.
- The check runs at most once a day, a failure is silent, and a version that cannot be parsed is
  never treated as newer. A version notice must not be able to break a session.
- The plugin never updates itself. Updating runs new code on the user's machine, and the injected
  context says so rather than leaving the model to decide.
- `PRIVACY.md` no longer claims there is no bundled network client, because that would now be
  false, and describes exactly what the opt-in request sends: nothing about the user or the
  repository.
- `validate_release.py` checks that both `SessionStart` matchers stay anchored. An unanchored
  `compact` is how one event starts matching another.

## [1.1.15] — 2026-09-02

### Added
- `lifecycle recover --rebuild --task <task> --user-confirmed` recreates a lost or unusable state
  file. A repository can outlive its state — a stray delete, a fresh checkout, a different machine
  — and until now the only route back was to start over and lose the recorded task.
- The bytes it replaces are archived as `before-rebuild` under `.truedev-workflow/history/` before
  anything is written, so an unusable state file is still the only record of what happened.

### Changed
- The rebuild puts every user gate back at pending and restarts at the first step. Commits and
  touched test files show that work happened, never that anyone approved it; an over-generous
  reconstruction would retire the remaining gates in silence, which is worse than repeating them.
- `--rebuild` and `--accept-current-branch` are mutually exclusive, and `--rebuild` stays out of the
  gate allowlist because it writes — unlike the branch rebinding, it cannot run while a gate is open.

## [1.1.14] — 2026-09-02

### Added
- `second_opinion` in `truedev.project.json`: an object with exactly `scope` and `review`, each
  naming one reviewer to consult before that gate opens — another installed skill, or a subagent
  brief. `project-config init` takes `--second-opinion-scope` and `--second-opinion-review`.
- SCOPE and REVIEW consult the named reviewer and present its findings as their own attributed
  block, so the reader can tell an outside view from the author's own.

### Changed
- The reviewer runs **before** `gate`, never after. An open gate blocks subagent launches, so a
  review deferred to that point cannot happen at all — the layer would look optional and be absent.
- `null` is a reported fact, not a silent skip: the step writes `second opinion: not configured` in
  its evidence. An unmentioned reviewer reads as one that was taken and agreed.
- `project-init` asks once at `INPUT_VALIDATION` and keeps the answer in `docs/REQUIREMENTS.md`
  instead of asking again at every phase.

## [1.1.13] — 2026-09-02

### Added
- Adoption asks about each test layer separately and records each answer in its own field:
  `test_setup` for the unit runner, `e2e_setup` for the browser layer, `integration_test` for a
  real-client layer such as a bot driven through an ordinary user account. One offer covering three
  different decisions meant the two a project most needed were never made.
- The offers themselves are written out in `references/project-config.md`, with what each layer
  costs and what it buys. The person who most needs the offer is the one who has not heard of the
  tool, and "set up an integration client?" is not a question they can answer.
- `adopted_from: "empty"` marks a repository adopted before it had any code. The first step that
  finds a manifest runs the dialogue again instead of reporting "not configured" for the rest of
  the project's life; `detect` reports the same condition as `adopted_from_hint`.

### Changed
- Silence is not a decline. An unanswered offer records nothing and stands again at the next slice
  that adds real logic; `declined:once` returns once; `declined:always` never returns.
- Installing an accepted layer belongs to the first slice that needs it, in that branch, through
  the same review as the code. Credentials stay in the environment, and an integration layer that
  needs real ones does not run in CI by default.

## [1.1.12] — 2026-09-02

### Added
- `status` now names the open gate and the single next action, so reading it does not require
  working out which command applies to the step it just printed. That inference is where a run
  talks itself into approving its own gate.
- A deliberate compact bypass stays visible: `status` prints `compact_released: before <STEP> at
  <time>` for the rest of the run. The receipt was already recorded and nothing displayed it.

### Changed
- One vocabulary across the runner, both skills, and the README. `complete` is accepted wherever
  `approve` was, and `skip-compact` wherever `release-compact` was, with one implementation and
  one receipt behind each pair. Both spellings pass the gate allowlist; the documentation and the
  status line use the second of each pair. The words a person reads are now the words the gate
  accepts.
- User gates are marked `[GATE]` in the step table rather than trailing `user-gate`.
- Both skills carry a command table, and the suggested prompts speak the same vocabulary.

## [1.1.11] — 2026-09-02

### Added
- `detect` reads a repository and reports its stack, package manager, build/lint/test/E2E
  commands, existing planning documents, and a suggested entry phase. The skills had been told
  not to assume a stack but were given no way to find out what the stack actually was, so the
  work fell back to whatever the model guessed from a directory listing.
- `truedev.project.json`, written only by `project-config init --user-confirmed`, records the
  project's own commands. A `null` entry states that a layer does not exist, which the skills
  now report as a skipped check instead of substituting a plausible command.
- `project-init start --from <PHASE> --user-confirmed` adopts earlier phases as `pre_existing`
  with one `adopt` receipt each. An existing repository previously had to regenerate
  requirements and a PRD it already had, or skip phases with no record of who decided that.
- `project-init next-slice` answers which slice is ready, with the blocked ones and their
  unmet dependencies. Slice selection was prose in the skill that hardcoded `docs/plan/`, so a
  custom plan directory was invisible and a blocked dependency was one misreading away. Both slice
  commands now take the plan directory from the project file when no flag is given.

### Fixed
- The non-Git fallback for locating a state root now stops at the home directory. A forgotten
  `.truedev-workflow/` high in the tree captured every directory beneath it, so unrelated work
  in a sibling project was gated by a workflow the user had abandoned months earlier.
- `--resume` no longer discards baseline eval runs when skill text changes. The baseline is
  instructed not to read the skill, so its answer cannot depend on it.
- Adopting the project description is ordered after the clean-tree preflight in both the skill and
  the step playbook. The two documents disagreed, and the earlier order wrote a task-owned file and
  then failed the preflight on that same file.

## [1.1.10] — 2026-09-02

### Fixed
- Benchmark provenance records a modified working tree, and the release gate refuses evidence
  produced from one. A commit id alone was not provenance: a run made with uncommitted edits
  claimed the commit it started from and so described neither that tree nor any released artifact.
- `lifecycle` resume now says where the task itself comes from. The restored summary carries enum
  values only, so narrowing attention to `references/steps.md` left the agent without the slice, its
  acceptance criteria, or the documents they reference.

### Changed
- The `positive-lifecycle-compact-resume` assertion listing the injected-context allowlist named four
  fields; the shipped contract has carried five since the validated slice reference was added, so the
  assertion matched no released version.

## [1.1.9] — 2026-09-01

### Security
- A single `&` no longer passes the gate allowlist. Command Prompt chains on it, so
  `git-preflight --expected-branch main&whoami` was accepted as a read-only command and ran the
  second half. Argument values are also confined to characters that carry no shell meaning.
- A state file replaced by a broken link is treated as tampering rather than absence. Existence was
  tested before link-ness in three places, so following the dangling link reported no active
  workflow and mutations were allowed.
- A branch mismatch in a related checkout now denies instead of being skipped. Opening a gate, then
  moving the gated checkout to another branch, let a sibling worktree mutate freely.
- Starting a workflow requires an ignore rule covering the whole state directory. A rule naming only
  the active file left archived receipts, which carry task and approval metadata, committable.

### Fixed
- Archive receipts include microseconds, so two archives in the same second no longer collide.
- `--resume` and grading reject an eval run whose prompt, assertions, skill text, or runner changed
  since it was produced; runs now record a fingerprint of everything they depend on.

### Documentation
- The CLOSE step described an impossible order: it asked for the close actions before recording the
  approval, while the open gate blocks exactly those actions. Approval is recorded first, which is
  what unblocks the tools, and the authorized actions follow.
- `project-init` states that Git is required. `start` resolves the repository root through Git and
  refuses unless the state directory is ignored, so it was never optional.
- The published benchmark records the version and commit that produced it, and is marked as
  describing 1.0.0. `validate_release.py --require-current-evidence` fails until the suite is rerun
  from the release SHA; the submission checklist now uses that flag.

## [1.1.8] — 2026-09-01

### Fixed
- An open gate inside a submodule now also stops work done from the parent checkout. Enclosing
  checkouts were already covered; the reverse direction was not, so the guard was asymmetric.
  Declared submodule paths are read from `.gitmodules` without spawning Git, and paths that are
  absolute or escape the repository are ignored.
- `inspect git-diff` refuses with an explanation when excluding the sensitive paths would exceed the
  command-line limit, instead of failing with an opaque operating-system error.
- Gate denials for the compact gate now name `lifecycle release-compact --user-confirmed`, so a host
  that never emits a compact event does not look like a dead end.
- Archiving and abandoning tolerate a state file removed underneath them.

### Documentation
- `SECURITY.md` states which tool names the `PreToolUse` matcher enumerates, that a tool introduced
  later would not be gated, and what widening the matcher to `.*` costs — roughly half a second per
  tool call on Windows.

## [1.1.7] — 2026-09-01

### Fixed
- Accepted the bare `py` launcher and `py -3.11` in gate-exempt commands. Only `py -3` was allowed,
  so the standard Windows launcher spelling was refused as if it were an unsafe command.
- Streamed `git ls-files` in `git-preflight` instead of buffering the whole index listing, so peak
  memory no longer grows with repository size, and decoded paths with `surrogateescape` so a name
  that is not valid UTF-8 stays testable rather than losing the bytes that identify it.

### Documentation
- `steps.md` now tells the REVIEW step to name the paths `inspect git-diff` withheld and treat each
  one as an unreviewed change rather than an absent one.

## [1.1.6] — 2026-09-01

### Security
- Refused a `.truedev-workflow` directory that a symlink or Windows junction redirects, which
  previously moved every state read and write outside the repository.
- Detected Windows junctions wherever symlinks were already rejected, so a junction can no longer
  present an arbitrary directory as a repository root.
- Extended an open gate to linked worktrees and enclosing checkouts such as submodules; work done
  from those directories used to bypass the gate entirely.
- Rejected line breaks in stored workflow text, and rendered every status field on a single line, so
  task or specification text can no longer forge status lines the model is told to trust.

### Fixed
- Emitted UTF-8 regardless of the console code page. Any character outside a Windows ANSI code page
  previously turned `status`, `git-preflight`, `validate-slices`, and hook output into an unhandled
  `UnicodeEncodeError`, losing the hook's denial reason.
- Recorded the starting commit and reported it in `status`, so a history rewrite under an unchanged
  branch name is visible instead of silent.
- Stopped the Stop hook from blocking a turn forever when the host repeats a payload it cannot
  validate.
- Treated `*.env` names and trailing-dot or trailing-space variants as credential paths, and returned
  a clean refusal instead of a `ValueError` for a NUL byte in a runner path.

## [1.1.5] — 2026-09-01

### Security
- Hook launchers now require an absolute installed `PLUGIN_ROOT`, so an unset or relative value can
  no longer resolve to a `scripts/truedev_workflow.py` inside the repository under review.
- Both platforms use the same shell-neutral launcher, so a missing installation path is inert
  everywhere instead of denying every tool call on POSIX and running nothing on Windows.
- A relative runner in a gate-exempt command is resolved against the tool call's own working
  directory again; resolving it against the repository root approved one file while a different one
  would execute.
- A workflow bound to the `(detached)` or `(git-unavailable)` placeholder never satisfies the branch
  guard, and recovery refuses to record either placeholder as the active branch.

### Fixed
- Restored detection of conventional secret stores (`secrets/` directories, `secret(s).yaml|json|toml`
  and similar data files) while keeping ordinary source names such as `secrets.ts` unflagged.
- The diff inspector now names the paths it withholds instead of returning a silently shortened diff,
  and excludes them by pathspec so the command line no longer grows with the change set.
- `inspect git-diff --check` reports whitespace findings through its exit status instead of failing
  as if the inspection itself broke.

## [1.1.4] — 2026-09-01

### Fixed
- Made Windows hook launch commands independent of Command Prompt or PowerShell variable syntax and
  fail-open when the installed plugin root is unavailable.
- Preserved status, explicit recovery, and abandonment when Git metadata disappears; detached HEAD
  remains readable but can no longer be recorded as a recovered branch.
- Restored no-state hook inertness before tool-specific payload validation.
- Narrowed credential-path blocking to high-confidence files and excluded those files from the
  bundled Git diff inspector without blocking ordinary source names such as `secrets.ts`.
- Accepted repository-relative slice files from a custom plan directory and avoided a Git subprocess
  during normal repository-root discovery.
- Rejected incomplete nested Git markers and free-form slice-directory components before using them
  for hook root selection or compact-session context.
- Passed filtered Git diff filenames back as literal pathspecs so pathspec magic cannot reselect a
  sensitive file.

## [1.1.3] — 2026-09-01

### Security
- Replaced raw shell and Git gate exemptions with bounded, repository-confined runner inspection.
- Resolve the authoritative Git root before considering standalone workflow state, preventing nested
  state directories from shadowing an active repository.
- Serialize workflow mutations with cross-platform advisory locks and fail malformed hook payloads
  closed without tracebacks.
- Expanded sensitive-path detection for SSH keys, Terraform state, Docker credentials, kubeconfig,
  Composer auth, and common cloud credential files.
- Pinned CI actions and the Ruff dependency by immutable hashes.
- Added skill-local icon assets so Codex can load interface metadata without path warnings.
- Keep advisory lock files inside Git metadata so a rejected start cannot dirty the working tree.

## [1.1.2] — 2026-09-01

### Changed
- Reserved during local release preparation; its candidate changes were superseded by `1.1.3`
  before publication.

## [1.1.1] — 2026-09-01

### Fixed
- Kept lifecycle status and recovery usable on detached HEAD, with branch mismatch reported separately
  from malformed state.
- Added explicit compact-gate release when Codex does not emit a compact `SessionStart` event.
- Allowed narrow read-only evidence inspection while user gates are open without allowing shell chaining,
  redirection, sensitive-file reads, or a substitute runner.
- Validated and restored the active slice reference; handled non-UTF-8 slice files as controlled errors.
- Expanded sensitive-path detection for common credential, private-key store, and package-registry files.
- Made package filenames follow the manifest version and removed internal eval fixtures from public ZIPs.
- Hardened eval selection, empty aggregation, and the Go fixture used by release evals.
- Synced state directories after atomic replacement on platforms that support directory fsync.
- Fixed Windows hook commands to expand `PLUGIN_ROOT` in PowerShell.

## [1.1.0] — 2026-09-01

### Added
- Explicit, receipt-preserving lifecycle branch recovery and fail-closed workflow abandonment.
- Deterministic slice dependency validation for malformed IDs, missing nodes, self-dependencies, and cycles.
- File-backed internal eval fixtures, recovery cases, and near-miss trigger checks for both skills.

### Changed
- Automated TEST now precedes the manual VERIFY gate.
- Backend and other non-UI slices record COMPONENTS as not applicable without an empty approval gate.
- Architecture robustness uses evidence-backed `covered`, `deferred`, or `N/A` classifications.
- Skill metadata and default prompts now follow the current Codex skill schema.

### Security
- State reads reject symlinks and files larger than 1 MiB.
- Recovery never fabricates approval receipts; abandonment archives the exact original state bytes.

## [1.0.0] — 2026-08-31

### Changed
- Ported the package from its legacy agent-host format to a native Codex plugin and repo marketplace.
- Replaced vendor-specific frontmatter, slash commands, task-list calls, and legacy instruction output with
  portable Agent Skills instructions, `$` invocation, Codex plans, and `AGENTS.md` integration.
- Replaced Bash/jq hooks with a cross-platform Python runner and native Codex hook schema.
- Made project-init and lifecycle stack-neutral; repository commands and architecture choices are
  discovered from the actual project rather than hardcoded to React/Node tooling.
- Replaced automatic pull/stage-all/commit/push/merge/delete behavior with explicit authorization and
  Git preflight requirements.

### Security
- State parsing and transition validation now fail closed for matched mutation tools.
- State is resolved from the Git root, written atomically, and protected by a versioned schema.
- Compact restoration injects only allowlisted enum/status context rather than raw state content.
- Compact and approval gates cover Bash, `apply_patch`, subagent, and matched MCP tool calls.
- Shell-control chaining is rejected for the narrow approval-command exemption.

### Added
- Sixteen deterministic tests covering plugin layout, state validation, gates, compaction,
  prompt-injection resistance, nested working directories, Git preflight, project-init transitions,
  and receipt archival.
- Formal P0–P2 upstream audit with fix mapping.
- Cross-platform GitHub Actions validation, deterministic public-package creation, and release checks.
- Public listing assets, privacy, terms, support, security, and submission documentation.
- A reviewer-ready evaluation set with five positive and three negative cases.

### Fixed
- Windows hooks now use the working `python` launcher instead of assuming `py -3` is registered.

## [0.2.0] — 2026-08-27

### Changed
- GitHub operations in `lifecycle` now go through the `gh` CLI first (`gh pr create`,
  `gh pr merge --squash --delete-branch`), with the GitHub MCP server as the fallback.
  Previously the skill mandated the MCP server and explicitly forbade `gh`, which stalled
  `CLOSE` whenever the MCP connection dropped.

### Added
- README — an ASCII diagram of both skills: the `project-init` phases with the artifact
  each one writes, the slice handoff into `lifecycle`, and which steps are user gates
  versus compact gates.
- README — an install path for users with no SSH key on GitHub. The `owner/repo`
  shorthand clones over SSH; the explicit HTTPS url and a local checkout both work as
  marketplace sources instead.

### Note
- Installs made while `0.1.0` was current may hold a stale cache because the legacy host keyed its
  plugin cache by version. This historical refresh command does not apply to the Codex port.

## [0.1.0] — 2026-08-21

First public release.

### Added
- `project-init` skill — turns a spec into structured docs:
  `INPUT_VALIDATION → PRD → ARCHITECTURE → PLANNING → DECOMPOSITION → FINALIZE`.
  DECOMPOSITION writes task slices to `docs/plan/`.
- `lifecycle` skill — drives one feature end-to-end:
  `CONTEXT_CHECK → SCOPE → PLAN → COMPONENTS → IMPLEMENT → VERIFY → TEST → REVIEW → DOCUMENT → CLOSE`.
- Three hooks enforcing the lifecycle contract: `check-compact-gate.sh`
  (`PreToolUse(Agent)`), `inject-lifecycle-state.sh` (`SessionStart(compact)`),
  `check-lifecycle-gate.sh` (`Stop`).
- Marketplace manifest — the repo installs directly as a plugin marketplace.
- MIT license.

### Fixed
- `check-lifecycle-gate.sh` omitted `COMPONENTS` from its ordered step list, so the
  `COMPONENTS` user gate was never enforced by the `Stop` hook.

### Notes
- Optional agents and skills (design agents, second-opinion and design-system skills,
  GitHub and Jira MCP, Storybook) are not bundled. Every step that uses one falls back
  to a documented in-house path instead of blocking.

[0.2.0]: https://github.com/UnBergant/bergant-workflow/releases/tag/v0.2.0
[0.1.0]: https://github.com/UnBergant/bergant-workflow/releases/tag/v0.1.0
