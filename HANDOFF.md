# Handoff

Last updated: 2026-12-20

## State

Working v1: `icebox save` / `restore` (aliases `freeze` / `thaw`), `list`,
`snapshots`, auto mode (`enable` / `disable` / `status` / `daemon` /
`tmux-conf`). Supports Claude Code, Codex, OpenCode and Goose. Packaged as
a Nix flake (packages, overlay, checks). Tested: unit + end-to-end on a
private tmux socket.

Deployed: added to raf's Home Manager (`nixos-config` input
`agent-session-icebox`, commit 1cf546d), Linux only, not on the Mac.

## In progress

Nothing active. Auto mode for raf is deliberately off — if wanted, the
`icebox tmux-conf` block goes into `dotfiles/tmux.conf` in `nixos-config`
(HM-managed tmux.conf, so `enable` won't touch it).

## Next ideas

- macOS support (currently Linux-only via `/proc`) — needs a decision on
  process discovery first.
- More agent tools, same pattern as the existing four.
- Snapshot format is JSON in `~/.local/state/agent-session-icebox/`;
  consider a schema/version field before it evolves further.

## Open questions

- None open.
