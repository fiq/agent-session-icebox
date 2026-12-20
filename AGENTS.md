# AGENTS.md — operating contract

Read this file before doing any work in this repository. It is the shared
contract between humans and agents working here.

## What this project is

`icebox` is a single-file Python tool that freezes AI coding-agent sessions
running in tmux (Claude Code, Codex, OpenCode, Goose) into JSON snapshots,
and thaws them later: same tmux windows and panes, same working folders,
each agent resumed into its own conversation.

Right-sizing is deliberate: one script (`icebox`), stdlib only, no Python
packages, Linux only. Do not add dependencies, a package directory, or a
daemon framework without recording why in a handoff. If a change would
break "copy one file and it works", flag it before making it.

## Repo layout

```
icebox          the whole program (CLI, snapshot, restore, auto mode)
package.nix     Nix package; flake.nix wraps it (packages, overlay, checks)
tests/          unit + end-to-end tests; e2e uses a private tmux socket
README.md       user-facing docs — keep in sync with any behaviour change
AGENTS.md       this contract
HANDOFF.md      where active work continues; update it when you stop
```

## Canonical commands

| Command                                    | When                          |
|--------------------------------------------|-------------------------------|
| `python3 -m unittest discover -s tests -v` | after any change, before commit |
| `nix flake check`                          | before pushing                |
| `nix build`                                | when `package.nix` or `flake.nix` changed |

All checks must pass before you commit. `nix flake check` runs the same
tests inside the Nix sandbox.

## Rules

- **Never touch the real tmux server or the user's real agents** in tests
  or example commands. The end-to-end tests use a private socket on
  purpose; keep it that way.
- **Snapshots are sensitive.** They contain folder paths and command
  lines. Never commit one, never print one in full, never add one to the
  repo.
- **Linux only.** The tool reads `/proc`. Don't add macOS paths; if macOS
  support starts, it is a recorded decision, not a drive-by.
- **README is part of the change.** If behaviour changes, the README
  changes in the same commit.
- **Commits:** lowercase prefix style, e.g. `icebox: restore windows in
  saved order`. No AI attribution trailers.
- **No secrets, no build artefacts.** `result*` and `__pycache__/` stay
  ignored.

## Workflow

```
read AGENTS.md + HANDOFF.md
        │
        ▼
smallest sufficient change ──► tests ──► README ──► HANDOFF.md ──► commit
```

1. Read `HANDOFF.md` to see where the last session stopped.
2. Make the smallest change that does the job.
3. Run the tests. Run `nix flake check` before pushing.
4. Update `README.md` if user-visible behaviour changed.
5. Update `HANDOFF.md`: what changed, what's next, any open questions.
6. Commit and push.

## Continuing work

`HANDOFF.md` is the recovery point. If it is stale or missing, write it
before you finish: what the project state is, what you were doing, what
the next step is. A new session should be able to continue from it alone.
