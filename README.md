# agent-session-icebox

Freeze your AI coding-agent sessions before you shut down, then thaw them
when you're back: same tmux windows, same panes, same folders, each agent
resumed into its own conversation.

```
before shutdown                            after reboot
───────────────                            ────────────
tmux                                       tmux
├─ api      claude  (session 16cb…)  ──►   ├─ api      claude --resume 16cb…
├─ infra    codex   (thread 01a2…)   ──►   ├─ infra    codex resume 01a2…
├─ docs     opencode (ses_dd…)       ──►   ├─ docs     opencode -s ses_dd…
└─ scratch  zsh                      ──►   └─ scratch  zsh
          icebox save                              icebox restore
```

Supports **Claude Code**, **Codex**, **OpenCode** and **Goose**.

## Install

Needs Linux, tmux and Python 3.9 or newer. No Python packages needed.

**Nix (try it):**

```sh
nix run github:fiq/agent-session-icebox -- save
```

**Nix (install to your profile):**

```sh
nix profile install github:fiq/agent-session-icebox
```

**NixOS or Home Manager (flake):**

```nix
# flake.nix
inputs.icebox.url = "github:fiq/agent-session-icebox";

# then, in a module
environment.systemPackages = [ inputs.icebox.packages.${pkgs.stdenv.hostPlatform.system}.default ];
# or: home.packages = [ ... ];
# or use the overlay: nixpkgs.overlays = [ inputs.icebox.overlays.default ];
#     and then pkgs.agent-session-icebox
```

**Anything else (one file):**

```sh
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/fiq/agent-session-icebox/main/icebox -o ~/.local/bin/icebox
chmod +x ~/.local/bin/icebox
```

## Use

```sh
icebox save       # snapshot every running agent (alias: icebox freeze)
icebox restore    # bring them all back          (alias: icebox thaw)
```

Where `restore` puts things:

| You run it…              | It…                                              |
|--------------------------|--------------------------------------------------|
| inside tmux              | adds the windows to your **current** session     |
| outside tmux             | creates a session called `agents` and attaches   |
| with `-s NAME`           | always creates a new session called `NAME`       |

Agents that are already running are skipped, so running `restore` twice
does not give you two copies. Use `--force` to resume them anyway.

Other commands:

| Command                     | What it does                                   |
|-----------------------------|------------------------------------------------|
| `icebox list [SNAPSHOT]`    | show what a snapshot holds                     |
| `icebox snapshots`          | list saved snapshots, marking the latest       |
| `icebox restore --dry-run`  | print the tmux commands without running them   |
| `icebox restore --agents-only` | skip windows that had no agent in them      |
| `icebox restore SNAPSHOT`   | restore an older snapshot (name from `snapshots`) |

## Auto mode

Let tmux do it for you:

```sh
icebox enable     # restore when tmux starts, save every 5 minutes
icebox status     # check it
icebox disable    # turn it off
```

`enable` adds a marked block to your `tmux.conf`. When the tmux server
starts it runs a small background saver that:

1. **Restores** your latest snapshot into the first tmux session, once per
   server. Reloading `tmux.conf` does not restore again.
2. **Saves** every few minutes while tmux runs. Saves only happen when it
   finds at least one agent, so a fresh, empty desktop never replaces a good
   snapshot.
3. **Stops** when the tmux server exits.

Options: `--interval SECONDS` (default 300) and `--no-restore` (save only).
Enabling also starts the saver on a tmux server that is already running,
without restoring into it.

**Is your tmux.conf managed by Nix or Home Manager?** `enable` will not
touch a read-only file. Print the lines and add them yourself:

```sh
icebox tmux-conf
```

```nix
# Home Manager
programs.tmux.extraConfig = ''
  run-shell -b 'icebox daemon --socket "#{socket_path}" --interval 300'
'';
```

## What a restored pane does

```
your shell, interactive (rc files, PATH, aliases)
  └─ loads direnv's env for the folder, if you use direnv
       └─ claude --resume <id>   (or codex / opencode / goose)
            └─ when you quit the agent: a normal shell in the same folder
```

- Nothing is typed into a pane. Each pane starts its command directly, so
  shell prompts at startup (like "source this .env?") wait for you.
- Panes that were running something else (`vim`, `htop`, a server) open a
  shell showing `was: <command>`. Nothing is re-run for you.
- Agents running in a terminal outside tmux are saved too, each in its own
  window.

## How it finds each session

| Tool        | Session ID comes from                                           | Resumed with                              |
|-------------|------------------------------------------------------------------|-------------------------------------------|
| Claude Code | `~/.claude/sessions/<pid>.json`                                  | `claude --resume <id>`                    |
| Codex       | the session file the process has open (the main thread, not subagents) | `codex resume <id>`                 |
| OpenCode    | `-s` on its command line, else the newest session for its folder in its database | `opencode -s <id>`        |
| Goose       | the newest session for its folder in its database               | `goose session --resume --session-id <id>` |

If no ID is found, it falls back to each tool's "continue the last session"
option.

## Settings

| Environment variable           | Effect                                                  |
|--------------------------------|---------------------------------------------------------|
| `ICEBOX_CLAUDE_ARGS` (and `_CODEX_`, `_OPENCODE_`, `_GOOSE_`) | extra args for the resume command, e.g. `--model opus` |
| `ICEBOX_CLAUDE_BIN` (and the others) | program to run instead of `claude`, etc.          |
| `ICEBOX_KEEP`                  | how many snapshots to keep (default 50)                 |
| `ICEBOX_TMUX`                  | tmux command, e.g. `tmux -L work`                       |
| `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` | honoured as each tool does |

Snapshots are JSON files in `~/.local/state/agent-session-icebox/`, a
folder only you can read. They hold folder paths and command lines, so
treat them like shell history.

## Limits

- **Linux only.** It reads `/proc` to find processes. macOS is not supported yet.
- **Resume, not replay.** The conversation comes back. Running commands,
  servers and unsaved editor buffers do not.
- **OpenCode without `-s`**: if you ran two OpenCode sessions in the same
  folder at once, it picks the most recently active one.
- **Goose** support reads Goose's local session database and has been
  tested less than the others.
- Restoring while the original agents are still running on another machine
  sharing the same home folder would resume the same conversation twice.

## Development

```sh
python3 -m unittest discover -s tests -v   # unit + end-to-end tests
nix flake check                            # same tests, in the Nix sandbox
```

The end-to-end tests start a private tmux server on its own socket, with
fake agent programs, so they never touch your real tmux or agents.

## License

MIT. See [LICENSE](LICENSE).
