# TrueDev Workflow

**English** | [Русский](README.ru.md)

A Codex plugin that keeps a long task from drifting.

On a task that runs for hours, an agent tends to wander. It edits files nobody asked about, calls
work finished without running anything, and commits or pushes on its own initiative. TrueDev breaks
the work into named steps and stops at the ones that matter, waiting for you to say yes out loud.
While such a gate is open, changes to the repository are blocked — not by the agent promising to
behave, but by Codex hooks that refuse the tool call, and by a runner that will not record your
approval of evidence that changed after the gate opened.

![TrueDev workflow overview](docs/images/workflow-overview.png)

## What you get

| Component | What it does |
| --- | --- |
| `project-init` skill | Turns a specification into requirements, a PRD, architecture decisions, phases, and dependency-ordered slices |
| `lifecycle` skill | Walks one slice from context through scope, plan, implementation, tests, review, docs, and closeout |
| Codex hooks | Refuse file-changing tools while a gate is open, and check the state file when a turn ends |
| Python runner | Owns the state file: validated transitions, atomic writes, an archive of completed receipts, and a Git safety check |
| Gate integrity check | Fingerprints the working tree when a gate opens and refuses the approval if anything moved since |

The skills do not assume a stack. They read your repository to find out how it builds and tests
itself rather than reaching for npm, React, Vitest, Playwright, or a `master` branch.

## Requirements

- Codex with plugin and hook support
- Git
- Python 3.9 or newer — `python3` on macOS and Linux, `python` on Windows
- Write access to the repository's `.git` directory: the runner keeps its lock there. In a sandbox
  that makes `.git` read-only, workflow transitions stop with an error that says so

Codex shows you each hook and asks you to trust it by hash. Without trusted hooks the skills and the
runner still work and the integrity check still refuses an approval of moved evidence, but nothing
stops a change at the moment it is made.

## Two editions

| | GitHub edition | Directory edition |
| --- | --- | --- |
| Skills and runner | Yes | Yes, with the runner copied into each skill |
| Gate integrity check | Yes | Yes |
| Codex hooks | Yes — changes are refused as they happen | No — the directory does not accept lifecycle hooks yet |
| Compact checkpoint | Cleared by the host's compact event, once the hooks are trusted | You compact, then confirm with `skip-compact --user-confirmed` |
| Update notice | At session start | None |

Both are built from this repository by `scripts/package_plugin.py`. The `enforcement:` line of
`lifecycle status` tells you which edition is installed. It cannot see whether you have trusted the
hooks: check that in `/hooks`, again after every update.

## Install

```text
codex plugin marketplace add itpartypattaya/truedev-codex-workflow --ref main
codex plugin add truedev-workflow@truedev-workflow
```

Start a new Codex task afterwards so the skills and hooks load. Open `/hooks` in the Codex CLI to
review the bundled hooks and trust them.

### If the hooks show `Failed`

Codex reinstalls a plugin from a Git marketplace when it starts and can then drop the hook approval,
even though the plugin has not changed:
[Codex issue #56793](https://github.com/openai/codex/issues/56793). The hooks show `Failed`, and an
open gate no longer blocks changes. Installing from a local directory avoids it:

1. Download the ZIP of the [latest release](https://github.com/itpartypattaya/truedev-codex-workflow/releases/latest),
   compare its SHA-256 with the one in the release notes, and extract it to a permanent directory.
2. Open [`.agents/plugins/marketplace.json`](.agents/plugins/marketplace.json), switch the page to the
   tag of that release, and save the raw file under the same path inside the directory.
3. If the TrueDev marketplace is already configured, run
   `codex plugin marketplace remove truedev-workflow` first. Then run:

   ```text
   codex plugin marketplace add "<absolute-path-to-extracted-directory>"
   codex plugin add truedev-workflow@truedev-workflow
   ```

4. Start a new Codex task and trust the hooks in `/hooks`. Restart Codex and check that they are
   still trusted.

To update, repeat these steps with the new ZIP. There is no Git clone to compare with in this setup, so
the default [update notice](#updates) stays silent: set `TRUEDEV_UPDATE_CHECK=network` or watch the
releases. The `marketplace upgrade` command that the notice names is for Git marketplaces only and does
not update this install.

### Working on the plugin

To work on the plugin itself, point the marketplace at your checkout:

```text
codex plugin marketplace add <absolute-path-to-this-checkout>
codex plugin add truedev-workflow@truedev-workflow
```

## Using it

```text
$project-init Analyze docs/spec.md and prepare implementation-ready project documentation.
$project-init status

$lifecycle Start the next approved slice.
$lifecycle status
$lifecycle Continue the active step.
```

Approvals happen in conversation. At a gate the skill shows you what it did, states what it wants to
do next, and stops. When you approve that specific step, the skill records it through the runner. A
vague "go on" does not count as approval when the decision is unclear — you have to name the thing
you are approving.

If something is not right, say what to change. The skill reopens that step with `revise`, the agent
can work again, and what you approved earlier stays approved. The step then stops at its gate once
more.

## The flow

```text
specification
  → INPUT_VALIDATION → PRD → ARCHITECTURE → PLANNING → DECOMPOSITION → FINALIZE
  → docs/plan/slice-NNN-*.md
  → CONTEXT_CHECK → SCOPE → PLAN → COMPONENTS → IMPLEMENT
  → TEST → VERIFY → REVIEW → DOCUMENT → CLOSE
```

`project-init` produces the plan once. `lifecycle` then runs per slice. Five of its ten steps are
gates that wait for you: SCOPE, COMPONENTS, VERIFY, REVIEW, and CLOSE.

The pieces fit together like this. The agent drives the skills, the skills drive the runner, the
runner owns the state file, and the hooks check the current gate before every tool call their matcher covers:

![How TrueDev fits together: hooks, agent, skills, and the state machine](docs/images/architecture.png)

After PLAN the lifecycle asks you to compact the Codex session, because the plan is long and the
implementation should not carry it. Compacting clears that gate and hands the next session a short
summary — the workflow name, the current step, its status, and the slice file. Your task text and
raw state never make it into that summary. If your Codex build does not emit a compact event,
you have not trusted the hooks, or you installed the directory edition, which has no hook to observe it, compact the session yourself
and release the gate with `lifecycle skip-compact --user-confirmed`. Until it is released the runner
refuses every transition.

## Starting on a project that already exists

Most repositories are not empty, and the skill is not allowed to guess what yours is. So it asks. In
the commands below, `<RUNNER>` is the bundled script the plugin installs, at
`<plugin-root>/scripts/truedev_workflow.py`; the skill runs these for you, and you can run them
yourself to see the same answers.

```text
python3 <RUNNER> detect
```

That prints, as JSON, the stack and package manager it found, the build, lint, test, and E2E commands
that actually exist, which planning documents are already written, and the phase it suggests you
enter at. It only reads files. It writes nothing and decides nothing.

You confirm the commands once, and they go into `truedev.project.json` in the repository root:

```text
python3 <RUNNER> project-config init --build "npm run build" --test "npm test" --user-confirmed
```

From then on the skill runs your commands instead of reaching for npm or Vitest. A command recorded
as `null` means that layer does not exist here, and the skill says the check was skipped rather than
inventing one. The file is committed with the project, and it is never written without your
confirmation.

If the project already has requirements, a PRD, or an architecture document, you can enter the
process partway instead of regenerating them:

```text
python3 <RUNNER> project-init start --project "app" --spec "docs/spec.md" \
  --from PLANNING --user-confirmed
```

The earlier phases are recorded as pre-existing, with your explicit receipt against each one. The
workflow never claims it reviewed a document it did not write.

When it is time to pick the next slice, the runner answers rather than the model:

```text
python3 <RUNNER> project-init next-slice
```

It returns the first pending slice whose dependencies are all completed, or names exactly which
slices are blocked and on what. Without `--plan-dir` it uses the plan directory from
`truedev.project.json`.

## Commands

The skills run these for you. `<RUNNER>` is the bundled script at
`<plugin-root>/scripts/truedev_workflow.py`.

| Command | What it does |
| --- | --- |
| `project-init start --project <name> --spec <source>` | Spec → requirements → PRD → architecture → plan → slices |
| `project-init start ... --from <PHASE> --user-confirmed` | Start partway, adopting what the repository already has |
| `project-init status` | Which phase you are on, and the one next action |
| `project-init complete --phase <PHASE> --user-confirmed` | Your approval on a phase gate. Without it the next phase does not start |
| `project-init next-slice` | Which slice is ready, and why the others are not |
| `lifecycle start --task <task> --slice <file>` | Open a lifecycle for one slice. The skill runs `git-preflight` before it |
| `lifecycle status` | The step table, the open gate, the one next command, and when to run it. `--all-changes` lists every path changed since the gate opened |
| `lifecycle complete --step <STEP> --user-confirmed` | Your approval on a user gate. The only thing that clears one |
| `lifecycle revise --step <STEP> --reason <REASON> --user-confirmed` | You want more work before approving: `changes-requested`, `check-failed`, or `evidence-changed`. `project-init revise --phase <PHASE>` does the same for a phase |
| `... complete ... --user-confirmed --accept-changes` | Approve a gate even though the repository changed while it was open, after you have seen the changed paths. Recorded as its own receipt |
| `lifecycle skip-compact --user-confirmed` | Continue without compacting, on purpose. Recorded, and shown by `status` afterwards |
| `lifecycle recover --accept-current-branch --user-confirmed` | Rebind a workflow whose branch changed underneath it |
| `lifecycle recover --rebuild --task <task> --user-confirmed` | Recreate a lost or damaged state file. Starts the steps over; every gate comes back pending |
| `lifecycle abandon --user-confirmed` | Keep the original state in history and start clean |
| `detect` / `project-config show` | What this repository is, and the commands you confirmed |

`approve` and `complete` are the same command, and so are `release-compact` and `skip-compact`.
Both spellings work; the second of each pair is the one the documentation and `status` use.

## Where state lives

Everything active sits in `.truedev-workflow/` at the repository root, and it must be Git-ignored —
the runner refuses to start otherwise. Transitions are serialized, writes are atomic, invalid
transitions are rejected, and the receipt of a finished workflow — its state file, not the code or
documents it produced — is archived under `.truedev-workflow/history/`.

An open gate also covers linked worktrees, enclosing checkouts, and submodules declared in
`.gitmodules`, so moving to a sibling directory does not get you past it. A repository that merely
sits inside another one, without being its submodule, is not found from the outer one.

If the state file is damaged, matching tool calls fail closed until you fix it. `abandon
--user-confirmed` saves the original bytes before clearing the workflow, and `recover --rebuild`
does the same and starts the lifecycle over. If the branch changed under
a valid workflow, `recover --accept-current-branch --user-confirmed` rebinds it. A rebase of
the workflow's own branch that stops on a conflict needs no recovery: the agent can finish or abort it
unless a gate is open. With no active state, the plugin does nothing at all.

A repository can also outlive its state file — a stray delete, a fresh checkout, a different
machine. `recover --rebuild --task <task> --user-confirmed` recreates it, and puts the gates back at
the beginning rather than guessing how far the run had got. Your commits and your touched test files
show that work happened; they never show that you approved it. Anything that reconstructed
approvals from them would retire the remaining gates without you ever seeing them. The bytes of the
old state, if any survived, are kept under `.truedev-workflow/history/`.

## What the gates actually enforce

Hooks are guardrails, not a security boundary — please do not treat them as one. The pre-tool hook
sees Codex shell commands, `apply_patch`, subagents, and MCP calls that match the plugin's pattern.
Hosted tools and specialized tool paths may not emit hook events at all. Your repository
permissions, sandboxing, protected branches, CI, and provider-side authorization are what actually
hold the line.

The runner adds a second check that does not depend on what the host reports. When a gate opens it
records `HEAD` and a Git tree id of every non-ignored file, hashed through a temporary copy of the
index so yours is never touched. Approval recomputes it. If anything changed — an edit, a new file,
a commit, whichever tool made it — the approval is refused with the changed paths, and only
`--accept-changes` after you have seen them lets it through. This catches what hooks cannot see,
but only at the moment of approval, not as it happens. Git-ignored files and uncommitted changes
inside submodules are outside the fingerprint. Hashing writes unreferenced objects into the
repository's own `.git/objects`, which `git gc` removes. If the tree cannot be hashed, `status` and
the approval say "not checked" instead of reporting it clean.

While a gate is open the agent can still gather evidence, but only through the bundled `inspect
git-status`, `inspect git-diff`, and `inspect file` commands. Raw shell reads are blocked, because
Git helpers and PowerShell providers can turn a supposedly read-only command into code execution or
a read outside the repository. The diff inspector leaves out likely credential files and tells you
which ones it left out, so a short diff is never mistaken for a complete one.

A few details worth knowing; [`SECURITY.md`](SECURITY.md) has the full trust model:

- One launcher serves both platforms. It reads `PLUGIN_ROOT` inside Python and insists on an
  absolute installed path, so a broken installation does nothing instead of running a same-named
  script out of the repository you are reviewing. Python starts in isolated mode (`-I`), so a
  `subprocess.py` or any other module lying in that repository is not imported either.
- The state directory has to be a real directory inside the repository. A symlink or a Windows
  junction anywhere in that path is refused for reads and writes alike.
- Stored text carries no line breaks and status prints one field per line, so text from the
  repository cannot fake the status the model reads.
- The starting commit is recorded. The guard still compares branch identity, but `status` flags the
  commit as `MOVED` when history is rewritten under an unchanged branch name.
- Output is UTF-8 whatever the console code page says.

There is no telemetry, and the only network request the plugin can make is the opt-in update check
described below; [`PRIVACY.md`](PRIVACY.md) states exactly what is stored and where.

## Updates

An install stays on the version it was made with until someone updates it, so a stale install is
invisible unless something says so. At the start of a session the plugin compares the installed
version against the marketplace clone already on your disk — a local file read, no request — and
prints one line if a newer one is there:

```text
TrueDev Workflow 1.1.16 is available; 1.1.13 is installed.
```

It never updates itself. Updating a plugin runs new code on your machine, and that is your
decision, not a hook's.

| Environment variable | Effect |
| --- | --- |
| unset (default) | Local comparison only, at most once a day |
| `TRUEDEV_UPDATE_CHECK=network` | Also fetch the published manifest over HTTPS from this repository |
| `TRUEDEV_UPDATE_CHECK=off` | No check at all |

The network half is opt-in because reaching out is a different promise from reading a file. The
request carries no identifiers and no repository information; it asks a public file what version it
is. A failure is silent — a version notice must never be able to break a session. `PRIVACY.md` has
the full detail.

### The four hook wirings

| Hook event | What it does |
| --- | --- |
| `SessionStart(compact)` | Clears the compact checkpoint and injects a small allowlisted summary of the workflow state |
| `SessionStart(startup\|resume)` | Reports a stale install. Carries no enforcement at all — see [Updates](#updates) |
| `PreToolUse(Bash\|apply_patch\|Edit\|Write\|Agent\|spawn_agent\|mcp__.*)` | Refuses matching tool calls while a gate is open, except the runner's own read-only commands |
| `Stop` | Validates the state at the end of a turn, so a run cannot walk away from a step mid-flight |

### What the hooks do not enforce

Worth being precise, because the whole pitch is that hooks beat prompts:

- **The runner writes the state, not the model.** That is the main difference from a prompt-only
  workflow: a transition has to pass validation before it is written, so a step cannot quietly
  demote its own gate. What a model can still do is claim in prose that it ran a check it did not
  run — the state records the transition, not the truth of the work behind it.
- **Nothing is blocked until a gate is open.** Inside a step the agent edits, commits, and pushes as
  its Codex permissions allow. The block starts when the agent opens the gate, and opening it is an
  instruction to the model, not something a hook can force. An agent that never opens the gate is
  never stopped by one; `lifecycle status` shows which step it is really on.
- **The hook looks at the session's working directory.** It finds the workflow from the directory
  Codex reports for the call. When the session was opened in a parent folder or in another
  repository, a `workdir` argument or a path inside a patch that leads into the gated repository is
  not noticed. Open the session inside the repository. The integrity check still refuses the
  approval afterwards.
- **The pre-tool hook sees only what the host reports.** Hosted tools and specialized tool paths
  may emit no hook event at all, and a matcher that covered every tool would cost roughly half a
  second on each call. What is matched is blocked while a gate is open; what is not matched was
  never claimed to be.
- **`Bash` is matched, but the runner's own read-only commands pass.** That allowlist is the
  reason evidence can still be gathered at an open gate. It matches whole commands, and an argument
  with parentheses, brackets, or spaces has to be quoted, so it cannot smuggle a second one past it.
- **Everything below the hook layer is prose.** What TEST writes and how REVIEW stages are
  instructions to a model. The hooks bound the sequence, not the content.
- **Anything with write access can turn it off.** Deleting `.truedev-workflow/` ends enforcement.
  That is the intended way out, not a hole to plug. A damaged state file fails closed instead;
  no state file at all means the plugin does nothing.

Repository permissions, sandboxing, protected branches, CI, and provider-side authorization
remain the real boundary. This makes a long task survive a long session; it is not a security
control.

### What it costs you in context

The two skill descriptions are what a session always carries, because that is what the model
reads to decide whether a skill applies: **about 1,000 characters, roughly 255 tokens**. The
hooks cost nothing in context — they run in the harness, not in the model. Invoking a skill loads
its instructions, which is where the real cost sits, and only when you actually use it.

## Git safety

The workflow never pulls, stages everything, commits, pushes, opens or merges a PR, deletes a
branch, or removes a worktree on its own. Before it touches the repository it:

1. finds the real default and current branches instead of guessing;
2. looks for uncommitted work, likely credential files, and a Git operation already in progress;
3. leaves changes it does not own alone;
4. asks for explicit permission for anything external or destructive;
5. stages only the files belonging to the current task when you authorize a commit.

## Development

Run the test suite:

```text
python -m unittest discover -s tests -v
```

Validate the plugin and both skills:

```text
python <plugin-creator>/scripts/validate_plugin.py .
python <skill-creator>/scripts/quick_validate.py skills/lifecycle
python <skill-creator>/scripts/quick_validate.py skills/project-init
```

Check the release contract and build the public package:

```text
python scripts/validate_release.py
python scripts/package_plugin.py
python scripts/package_plugin.py --edition directory
```

The first ZIP is the full edition. The `directory` ZIP drops `hooks/`, copies the runner into each
skill, and gates both skills to Codex in their `agents/openai.yaml`. Both ZIPs deliberately leave out marketplace metadata, tests, eval definitions and fixtures,
screenshots, and repository-only docs. A skills-only submission must not declare
`interface.screenshots`; the review images in `docs/images/` are separate submission assets.

Before a release, `python scripts/validate_release.py --require-current-evidence` also checks that the
published benchmark was made on the code being released. It fails between releases, whenever the code
has moved on from the last eval run.

## Publishing

The publisher checklist, five positive and three negative review cases, the listing copy, and the
steps only the account owner can perform are in
[`docs/public-submission.md`](docs/public-submission.md). The benchmark is in
[`evals/results/benchmark.md`](evals/results/benchmark.md), with the responses and grades in JSON
beside it — one run per case, a behavioral comparison rather than a statistical claim, produced from
the exact commit it describes. Support goes through [`SUPPORT.md`](SUPPORT.md) and GitHub Issues.

## License

MIT. Maintained and published by Anton Vaskov as part of IT Party Pattaya. The original upstream
copyright and license are kept in [`LICENSE`](LICENSE).
