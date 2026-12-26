# Security Policy

## Supported version

Security fixes target the latest released version. During prerelease development, reports should
reference the exact commit SHA.

## Trust model

TrueDev Workflow coordinates a model-driven process. Its hooks and checks are guardrails, not a
complete security boundary. The authoritative controls remain Codex approvals and sandboxing, operating-system and
repository permissions, protected branches, CI, secrets management, and provider-side
authorization.

The plugin's synchronous `PreToolUse` hook can deny matched local shell, patch, agent, and MCP tool
calls while a compact or user-approval gate is active. Codex can have hosted or specialized tool
paths that do not emit the same hook event. Multiple matching hooks may also start concurrently.
Users must therefore treat the hook as a guardrail and review it through `/hooks` after every hash
change.

The shipped matcher enumerates the tool names Codex documents as able to change a repository:
`Bash`, `apply_patch` with its `Edit` and `Write` aliases, `Agent` and `spawn_agent`, and `mcp__*`.
A tool name introduced after this release would not match and would not be gated. To close that
residual risk rather than enumerate it, change the `PreToolUse` matcher in `hooks/hooks.json` to
`.*` and re-trust the hook through `/hooks`. This is a deliberate trade: the hook costs roughly half
a second per invocation on Windows, dominated by interpreter startup, and `.*` applies that cost to
every tool call including read-only ones. The enumerated default keeps read-heavy sessions
responsive; `.*` is the safer setting for an untrusted repository.

The plugin ships in two editions. The full edition, installed from the GitHub marketplace, bundles
the hooks described above. The directory edition, built for the ChatGPT Plugins Directory but not
listed there, bundles no hooks, because the directory does not accept lifecycle hooks; nothing there
stops a tool call while a gate is open. Both editions run the gate integrity check below, and `lifecycle status`
reports which edition is installed. It cannot tell whether Codex runs the bundled hooks: Codex skips
them until the user trusts them in `/hooks`, and again after an update, and a skipped hook blocks nothing.

When a gate opens, the runner records `HEAD` and a Git tree id of every non-ignored file, hashed
through a temporary copy of the index. The copy's assume-unchanged and skip-worktree bits are
cleared and `core.ignoreStat` is overridden first, so no tracked path is exempt from being looked at;
the user's own index keeps its flags. Approval recomputes both and refuses on any difference unless
the user accepts the listed changes with `--accept-changes`, which leaves its own receipt. This
check sees changes made through any path, including tools that emit no hook event, but it detects
at approval time rather than preventing at write time. It does not cover Git-ignored files,
uncommitted changes inside submodules, or the state directory itself. Hashing writes unreferenced
objects into the repository's `.git/objects`, which `git gc` prunes. A tree that cannot be hashed is
recorded and reported as unchecked, never as clean.

While the compact checkpoint is open the runner refuses every transition. In the directory edition
nothing observes compaction, so the checkpoint is released with `skip-compact --user-confirmed`
after the user confirms they compacted the task.

## Data and command boundaries

- Hook input is accepted as JSON on standard input and schema-checked before use.
- Repository roots are resolved before state access, and state is bound to the recorded root.
- State writes are atomic, use restrictive permissions where supported, and fsync the containing
  directory on platforms that allow it.
- Invalid active state fails closed for matched mutation tools. A denial names the field that is wrong
  and never repeats text from the state file.
- A gate-exempt command passes only as a whole. Unquoted arguments are limited to letters, digits, and
  path or branch characters, because PowerShell runs an unquoted parenthesis before the command itself.
- Compaction injects only allowlisted workflow names, enum values, statuses, a validated slice path,
  and a boolean compact flag. Free-form task, state, and transcript text is not elevated to developer context.
- Approval transitions require the explicit `--user-confirmed` flag after a named user decision.
- A missing compact event can be bypassed only with an explicit `release-compact --user-confirmed`
  receipt. Gate-time evidence inspection goes through the bundled runner, which confines file reads
  to non-sensitive regular files inside the Git root and disables external Git diff drivers.
  This is auditable workflow evidence, not cryptographic proof of human identity.
- Hook launchers run only an absolute installed path. An unset or relative `PLUGIN_ROOT` makes the
  launcher inert on every platform; it never falls back to a same-named script inside the repository
  under review. The launcher and the runner start in Python's isolated mode (`-I`), so neither the
  session directory nor `PYTHON*` variables add to the import path, and a module in the repository
  named like a standard one is not imported. On Windows the runner also ignores a `git.exe` lying in
  the current directory.
- A gate-exempt command that names the runner by a relative path is judged against the working
  directory of that tool call, which is the directory the command shell will use.
- Branch placeholders such as `(detached)` and `(git-unavailable)` identify no commit. They are
  never recorded by recovery and never satisfy the branch guard. The starting commit is recorded
  and a later history rewrite under the same branch name is reported by `status`.
- The state directory must be a real directory inside the repository. A symlink or Windows
  junction in that path is refused for both reads and writes, and junctions are rejected wherever
  symlinks are.
- An open gate also covers linked worktrees, enclosing checkouts, and submodules declared in
  `.gitmodules`, at any depth. An undeclared repository nested in the tree is not discovered from the
  outer one.
- Stored workflow text may not contain line breaks, and status fields are rendered on one line, so
  repository-controlled text cannot forge the status the model reads.
- Output is written as UTF-8 regardless of the console code page.
- The runner does not pull, stage all, push, merge, reset, delete branches, or remove worktrees.
- The plugin has no telemetry, credential store, or MCP server. Its only network request is the
  opt-in update check of the full edition, described in `PRIVACY.md`; the directory edition makes
  none.

## Known limitations

- Disabling or declining trust for hooks, or installing the directory edition, removes automatic
  mutation blocking. The integrity check still refuses approval of evidence that changed, but only
  when approval is attempted.
- Hooks deny nothing until a gate or the compact checkpoint is open. Opening a gate is an instruction
  to the model, so an agent that never opens one is not stopped.
- The hook locates the workflow from the working directory reported for the tool call. It does not read
  a `workdir` argument or the paths inside a patch, so a session opened outside the repository can
  change a gated one. The integrity check refuses the approval afterwards.
- A missing or shadowed Python executable prevents hook execution.
- An agent or external process with direct filesystem access can alter local state outside the
  runner; schema checks detect many but not all malicious environmental changes.
- Stop hooks can keep a workflow turn active but cannot prove that every external side effect was
  observed or reversed.
- User approval is interpreted conversationally by the host model and must be reviewed for the
  named gate and evidence.

## Reporting a vulnerability

Use GitHub's private security-advisory flow for this repository. If that flow is unavailable, open a
minimal public issue requesting a private contact channel without including exploit details,
credentials, personal data, or confidential repository content.

Include the affected version or SHA, operating system, Codex version, Python version, hook event,
minimal reproduction, impact, and whether the behavior requires trusted hooks. Maintainers will
acknowledge actionable reports, reproduce them, and coordinate a versioned fix and disclosure.
