"""Tests for icebox. Run: python3 -m unittest discover -s tests -v

Unit tests use temp folders in place of ~/.claude, ~/.codex etc. The tmux
tests start a private tmux server (its own socket, no config) with fake agent
programs, so they never touch your real tmux or agents. They are skipped if
tmux is not installed.
"""
import argparse
import contextlib
import io
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("icebox", str(ROOT / "icebox"))
_spec = importlib.util.spec_from_loader("icebox", _loader)
icebox = importlib.util.module_from_spec(_spec)
_loader.exec_module(icebox)


class TempDirs(unittest.TestCase):
    """Point every path icebox reads at a fresh temp folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="icebox-test-"))
        self.saved = {k: getattr(icebox, k) for k in
                      ("HOME", "STATE", "CLAUDE_DIR", "CODEX_DIR", "DATA_DIR", "CONFIG_DIR", "TMUX_CMD")}
        icebox.HOME = self.tmp / "home"
        icebox.STATE = self.tmp / "state"
        icebox.CLAUDE_DIR = self.tmp / "claude"
        icebox.CODEX_DIR = self.tmp / "codex"
        icebox.DATA_DIR = self.tmp / "data"
        icebox.CONFIG_DIR = self.tmp / "config"
        icebox.HOME.mkdir()
        # any tmux call goes to a server that does not exist
        icebox.TMUX_CMD = ["tmux", "-S", str(self.tmp / "no-such-socket")]

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(icebox, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)


def agent(tool, sid, cwd="/tmp"):
    return {"tool": tool, "session_id": sid, "cwd": cwd, "title": None, "pid": 1, "argv": []}


def snapshot(*windows):
    return {"version": 1, "saved_at": "2026-01-01T00:00:00", "host": "h", "windows": list(windows)}


def window(name, *panes, index=0, active=False, layout=None):
    ps = []
    for i, p in enumerate(panes):
        p = dict({"index": i, "id": f"%{i}", "cwd": "/tmp", "command": "zsh", "active": i == 0,
                  "agent": None, "foreground": None}, **p)
        ps.append(p)
    return {"session": "0", "index": index, "name": name, "layout": layout, "active": active, "panes": ps}


# ------------------------------------------------------------------ detection

class ToolDetection(unittest.TestCase):
    def test_plain_names(self):
        for t in ("claude", "codex", "opencode", "goose"):
            self.assertEqual(icebox.tool_from_names([t], [t]), t)

    def test_nix_wrapped_names(self):
        self.assertEqual(icebox.tool_from_names([".opencode-wrapp"], ["opencode"]), "opencode")
        self.assertEqual(icebox.tool_from_names([".claude-wrapped"], []), "claude")

    def test_node_launcher(self):
        self.assertEqual(icebox.tool_from_names(["node"], ["node", "/usr/lib/bin/claude", "--x"]), "claude")

    def test_codex_sandbox_helper_ignored(self):
        argv = ["codex-linux-sandbox", "--sandbox-policy-cwd", "/x"]
        self.assertIsNone(icebox.tool_from_names(["codex"], argv))

    def test_other_programs(self):
        self.assertIsNone(icebox.tool_from_names(["zsh"], ["zsh"]))
        self.assertIsNone(icebox.tool_from_names(["vim"], ["vim", "claude.md"]))


class ResumeCommands(unittest.TestCase):
    def test_with_ids(self):
        self.assertEqual(icebox.resume_cmd("claude", "abc"), "claude --resume abc")
        self.assertEqual(icebox.resume_cmd("codex", "abc"), "codex resume abc")
        self.assertEqual(icebox.resume_cmd("opencode", "ses_1"), "opencode -s ses_1")
        self.assertEqual(icebox.resume_cmd("goose", "g1"), "goose session --resume --session-id g1")

    def test_fallbacks_without_id(self):
        self.assertEqual(icebox.resume_cmd("claude", None), "claude --continue")
        self.assertEqual(icebox.resume_cmd("codex", None), "codex resume --last")
        self.assertEqual(icebox.resume_cmd("opencode", None), "opencode")
        self.assertEqual(icebox.resume_cmd("goose", None), "goose session --resume")

    def test_binary_override(self):
        os.environ["ICEBOX_CODEX_BIN"] = "/opt/codex"
        try:
            self.assertEqual(icebox.resume_cmd("codex", "1"), "/opt/codex resume 1")
        finally:
            del os.environ["ICEBOX_CODEX_BIN"]

    def test_extra_args_from_env(self):
        os.environ["ICEBOX_CLAUDE_ARGS"] = "--model opus --add-dir '/a b'"
        try:
            self.assertEqual(icebox.resume_cmd("claude", "x"), "claude --resume x --model opus --add-dir '/a b'")
        finally:
            del os.environ["ICEBOX_CLAUDE_ARGS"]

    def test_unknown_tool(self):
        with self.assertRaises(ValueError):
            icebox.resume_cmd("emacs", "x")


class PaneCommands(unittest.TestCase):
    def test_agent_in_zsh_loads_direnv_then_keeps_a_shell(self):
        cmd = icebox.pane_command({"agent": agent("claude", "abc")}, "/bin/zsh")
        self.assertIn("direnv export zsh", cmd)
        self.assertIn("claude --resume abc", cmd)
        self.assertTrue(cmd.startswith("/bin/zsh -ic "))
        self.assertTrue(cmd.endswith("; exec /bin/zsh -i"))

    def test_fish_gets_no_direnv_line(self):
        cmd = icebox.pane_command({"agent": agent("codex", "1")}, "/usr/bin/fish")
        self.assertNotIn("direnv", cmd)
        self.assertIn("codex resume 1", cmd)

    def test_other_program_is_shown_not_run(self):
        cmd = icebox.pane_command({"foreground": "vim notes.txt"}, "/bin/bash")
        self.assertIn("was: vim notes.txt", cmd)
        self.assertTrue(cmd.startswith("printf "))

    def test_plain_shell(self):
        self.assertIsNone(icebox.pane_command({}, "/bin/bash"))

    def test_quoting_survives_a_shell(self):
        cmd = icebox.pane_command({"foreground": "echo 'it''s' $HOME; rm -rf /"}, "/bin/sh")
        out = subprocess.run(["/bin/sh", "-c", cmd.split("; exec")[0]], capture_output=True, text=True).stdout
        self.assertEqual(out, "was: echo 'it''s' $HOME; rm -rf /\n")


# --------------------------------------------------------------- session IDs

class ClaudeSessions(TempDirs):
    def write(self, pid, **data):
        d = icebox.CLAUDE_DIR / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{pid}.json").write_text(json.dumps(data))

    def test_reads_state_file(self):
        self.write(42, sessionId="s1", cwd="/p", name="n", kind="interactive")
        self.assertEqual(icebox.claude_session(42), ("s1", "/p", "n"))

    def test_skips_headless_runs(self):
        self.write(43, sessionId="s2", cwd="/p", kind="print")
        self.assertEqual(icebox.claude_session(43)[0], "skip")

    def test_missing(self):
        self.assertEqual(icebox.claude_session(44), (None, None, None))

    def test_bad_json(self):
        d = icebox.CLAUDE_DIR / "sessions"
        d.mkdir(parents=True)
        (d / "45.json").write_text("{not json")
        self.assertEqual(icebox.claude_session(45), (None, None, None))


class CodexSessions(TempDirs):
    def rollout(self, name, sid, source, cwd="/w"):
        p = icebox.CODEX_DIR / "sessions/2026/01/01" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"type": "session_meta",
                                 "payload": {"id": sid, "cwd": cwd, "source": source}}) + "\n")
        return str(p)

    def test_picks_main_thread_not_subagents(self):
        main = self.rollout("a.jsonl", "main", "cli")
        sub = self.rollout("b.jsonl", "sub", {"subagent": {"other": "guardian"}})
        self.assertEqual(icebox.pick_codex_rollout([sub, main, "/dev/null"]), ("main", "/w"))

    def test_newest_main_thread_wins(self):
        old = self.rollout("a.jsonl", "old", "cli")
        new = self.rollout("b.jsonl", "new", "cli")
        os.utime(old, (1, 1))
        self.assertEqual(icebox.pick_codex_rollout([old, new])[0], "new")

    def test_ignores_files_outside_codex_dir(self):
        stray = self.tmp / "x.jsonl"
        stray.write_text(json.dumps({"payload": {"id": "x", "source": "cli"}}))
        self.assertEqual(icebox.pick_codex_rollout([str(stray)]), (None, None))

    def test_thread_name(self):
        icebox.CODEX_DIR.mkdir(parents=True, exist_ok=True)
        (icebox.CODEX_DIR / "session_index.jsonl").write_text(
            json.dumps({"id": "a", "thread_name": "old"}) + "\n" + json.dumps({"id": "a", "thread_name": "new"}) + "\n")
        self.assertEqual(icebox.codex_thread_name("a"), "new")


class OpenCodeSessions(TempDirs):
    def db(self, table, rows):
        d = icebox.DATA_DIR / "opencode"
        d.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(d / "opencode.db")
        con.execute(f"create table {table} (id, directory, title, time_updated, parent_id, time_archived)")
        con.executemany(f"insert into {table} values (?,?,?,?,?,?)", rows)
        con.commit()
        con.close()

    def test_session_flag_wins(self):
        self.assertEqual(icebox.session_from_argv(["opencode", "-s", "ses_9"]), "ses_9")
        self.assertEqual(icebox.session_from_argv(["opencode", "--session=ses_8"]), "ses_8")
        self.assertIsNone(icebox.session_from_argv(["opencode", "-c"]))

    def test_newest_top_level_session_for_folder(self):
        self.db("session_v2", [
            ("old", "/p", "Old", 1000, None, None),
            ("new", "/p", "New", 3000, None, None),
            ("child", "/p", "Child", 4000, "new", None),
            ("archived", "/p", "Gone", 5000, None, 1),
            ("elsewhere", "/q", "Q", 6000, None, None),
        ])
        self.assertEqual(icebox.opencode_lookup("/p", 0), ("new", "New"))

    def test_ignores_sessions_older_than_the_process(self):
        self.db("session", [("s", "/p", "T", 1000, None, None)])
        self.assertEqual(icebox.opencode_lookup("/p", 2000), (None, None))

    def test_no_database(self):
        self.assertEqual(icebox.opencode_lookup("/p", 0), (None, None))


class GooseSessions(TempDirs):
    def test_newest_for_folder(self):
        d = icebox.DATA_DIR / "goose/sessions"
        d.mkdir(parents=True)
        con = sqlite3.connect(d / "sessions.db")
        con.execute("create table sessions (id, name, working_dir, updated_at, parent_session_id, archived_at)")
        con.executemany("insert into sessions values (?,?,?,?,?,?)", [
            ("a", "A", "/p", "2026-01-01", None, None),
            ("b", "B", "/p", "2026-02-01", None, None),
            ("c", "C", "/p", "2026-03-01", "b", None),
        ])
        con.commit()
        con.close()
        self.assertEqual(icebox.goose_lookup("/p"), ("b", "B"))

    def test_no_database(self):
        self.assertEqual(icebox.goose_lookup("/p"), (None, None))


# ------------------------------------------------------------------ snapshots

class Snapshots(TempDirs):
    full = snapshot(window("w", {"agent": agent("claude", "s1")}))
    empty = snapshot(window("w", {}))

    def test_latest_follows_snapshots_with_agents(self):
        p1, moved = icebox.write_snapshot(self.full)
        self.assertTrue(moved)
        self.assertEqual((icebox.STATE / "latest.json").resolve(), p1.resolve())

    def test_empty_snapshot_does_not_move_latest(self):
        p1, _ = icebox.write_snapshot(self.full)
        p2, moved = icebox.write_snapshot(self.empty)
        self.assertFalse(moved)
        self.assertTrue(p2.exists())
        self.assertEqual(icebox.load(None)["windows"], self.full["windows"])

    def test_same_second_does_not_overwrite(self):
        p1, _ = icebox.write_snapshot(self.full)
        p2, _ = icebox.write_snapshot(self.full)
        self.assertNotEqual(p1, p2)

    def test_prune_keeps_latest(self):
        first, _ = icebox.write_snapshot(self.full)
        for i in range(4):
            (icebox.STATE / f"2099010{i}-000000.json").write_text(json.dumps(self.empty))
        icebox.prune(keep=2)
        left = icebox.snapshot_files()
        self.assertIn(first.resolve(), [p.resolve() for p in left])
        self.assertEqual(len(left), 3)  # 2 newest + latest

    def test_load_by_name(self):
        p, _ = icebox.write_snapshot(self.full)
        self.assertEqual(icebox.load(p.name)["windows"], self.full["windows"])
        self.assertEqual(icebox.load(p.stem)["windows"], self.full["windows"])
        with self.assertRaises(FileNotFoundError):
            icebox.load("nope")

    def test_same_content_ignores_time(self):
        other = dict(self.full, saved_at="2030-01-01T00:00:00")
        self.assertTrue(icebox.same_content(self.full, other))
        self.assertFalse(icebox.same_content(self.full, self.empty))


class Planning(unittest.TestCase):
    def test_running_sessions_become_plain_shells(self):
        snap = snapshot(window("w", {"agent": agent("claude", "live")}, {"agent": agent("codex", "dead")}))
        [w] = icebox.plan_windows(snap, live={("claude", "live")})
        self.assertIsNone(w["panes"][0]["agent"])
        self.assertIn("already running", w["panes"][0]["skipped"])
        self.assertEqual(w["panes"][1]["agent"]["session_id"], "dead")

    def test_window_dropped_when_everything_is_running(self):
        snap = snapshot(window("w", {"agent": agent("claude", "live")}))
        self.assertEqual(icebox.plan_windows(snap, live={("claude", "live")}), [])

    def test_force_resumes_anyway(self):
        snap = snapshot(window("w", {"agent": agent("claude", "live")}))
        [w] = icebox.plan_windows(snap, live={("claude", "live")}, force=True)
        self.assertEqual(w["panes"][0]["agent"]["session_id"], "live")

    def test_agents_only(self):
        snap = snapshot(window("a", {"agent": agent("claude", "x")}), window("b", {}, index=1))
        self.assertEqual([w["name"] for w in icebox.plan_windows(snap, agents_only=True)], ["a"])
        self.assertEqual(len(icebox.plan_windows(snap)), 2)

    def test_panes_sorted_by_index(self):
        w = window("w", {}, {})
        w["panes"].reverse()
        [out] = icebox.plan_windows(snapshot(w))
        self.assertEqual([p["index"] for p in out["panes"]], [0, 1])


# ------------------------------------------------------------ tmux.conf block

class AutoModeConfig(TempDirs):
    def setUp(self):
        super().setUp()
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def args(self, **kw):
        return argparse.Namespace(**dict({"interval": 300, "no_restore": False}, **kw))

    def test_block_contents(self):
        b = icebox.conf_block(120, restore=False)
        self.assertIn("run-shell -b", b)
        self.assertIn("daemon --socket", b)
        self.assertIn("#{socket_path}", b)
        self.assertIn("--interval 120", b)
        self.assertIn("--no-restore", b)
        self.assertNotIn("--no-restore", icebox.conf_block(300, restore=True))

    def test_enable_is_idempotent_and_disable_restores_file(self):
        conf = icebox.HOME / ".tmux.conf"
        conf.write_text("set -g mouse on\n")
        icebox.cmd_enable(self.args())
        icebox.cmd_enable(self.args(interval=60))
        text = conf.read_text()
        self.assertEqual(text.count(icebox.BLOCK_START), 1)
        self.assertIn("--interval 60", text)
        self.assertTrue(text.startswith("set -g mouse on\n"))
        icebox.cmd_disable(argparse.Namespace())
        self.assertEqual(conf.read_text().strip(), "set -g mouse on")

    def test_prefers_xdg_config_when_present(self):
        xdg = icebox.CONFIG_DIR / "tmux/tmux.conf"
        self.assertEqual(icebox.tmux_conf_path(), icebox.HOME / ".tmux.conf")
        xdg.parent.mkdir(parents=True)
        xdg.write_text("")
        self.assertEqual(icebox.tmux_conf_path(), xdg)

    def test_creates_conf_if_missing(self):
        icebox.cmd_enable(self.args())
        self.assertTrue(icebox.has_block((icebox.HOME / ".tmux.conf").read_text()))

    def test_strip_block_leaves_other_lines(self):
        text = "a\n" + icebox.conf_block() + "b\n"
        self.assertEqual(icebox.strip_block(text), "a\nb\n")


# --------------------------------------------------- end to end, private tmux

FAKE_AGENT = """#!/bin/sh
echo "$(basename "$0") $*" >> "$ICEBOX_TEST_LOG"
sleep 300
"""


@unittest.skipUnless(shutil.which("tmux"), "tmux not installed")
class WithTmux(TempDirs):
    """A private tmux server with fake `claude` and `codex` on PATH."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("claude", "codex"):
            f = self.bin / name
            f.write_text(FAKE_AGENT)
            f.chmod(0o755)
        self.log = self.tmp / "agents.log"
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.sock = str(self.tmp / "tmux.sock")
        icebox.TMUX_CMD = ["tmux", "-S", self.sock, "-f", "/dev/null"]
        # Absolute paths, so a shell rc that resets PATH can never reach a
        # real agent; a temp HOME keeps the user's rc files out of it.
        for name in ("claude", "codex"):
            os.environ[f"ICEBOX_{name.upper()}_BIN"] = str(self.bin / name)
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ.get('PATH', '')}", SHELL="/bin/sh",
                   HOME=str(icebox.HOME), ICEBOX_TEST_LOG=str(self.log))
        env.pop("TMUX", None)
        r = subprocess.run([*icebox.TMUX_CMD, "new-session", "-d", "-s", "main", "-x", "200", "-y", "50",
                            "-c", str(self.work)], env=env, capture_output=True, text=True)
        if r.returncode != 0:
            self.skipTest(f"cannot start tmux here: {r.stderr.strip()}")
        self.wait_for(lambda: self.t("display-message", "-p", "-t", "main:", "#{pane_current_command}") == "sh")

    def tearDown(self):
        subprocess.run([*icebox.TMUX_CMD, "kill-server"], capture_output=True)
        for name in ("claude", "codex"):
            os.environ.pop(f"ICEBOX_{name.upper()}_BIN", None)
        super().tearDown()

    def t(self, *a):
        return icebox.tmux(*a).strip()

    def wait_for(self, fn, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            v = fn()
            if v:
                return v
            time.sleep(0.1)
        self.fail("timed out")

    def logged(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_capture_finds_agent_and_its_session(self):
        pane = self.t("new-window", "-P", "-F", "#{pane_id}", "-n", "agent", "-c", str(self.work),
                      str(self.bin / "claude"))
        pane_pid = int(self.t("display-message", "-p", "-t", pane, "#{pane_pid}"))
        pid, tool = self.wait_for(lambda: icebox.find_agent(pane_pid)[0] and icebox.find_agent(pane_pid))
        self.assertEqual(tool, "claude")
        d = icebox.CLAUDE_DIR / "sessions"
        d.mkdir(parents=True)
        (d / f"{pid}.json").write_text(json.dumps({"sessionId": "sess-1", "cwd": str(self.work),
                                                   "kind": "interactive", "name": "demo"}))
        snap = icebox.capture(include_outside=False)
        agents = icebox.agents_in(snap)
        self.assertEqual(len(agents), 1)
        self.assertEqual(agents[0]["session_id"], "sess-1")
        self.assertEqual(agents[0]["title"], "demo")
        self.assertEqual(len(snap["windows"]), 2)
        self.assertEqual(icebox.session_keys(snap), {("claude", "sess-1")})

    def test_capture_notes_other_programs(self):
        pane = self.t("new-window", "-P", "-F", "#{pane_id}", "-c", str(self.work), "sleep 300")
        self.wait_for(lambda: self.t("display-message", "-p", "-t", pane, "#{pane_current_command}") == "sleep")
        snap = icebox.capture(include_outside=False)
        fg = [p["foreground"] for w in snap["windows"] for p in w["panes"] if p["foreground"]]
        self.assertEqual(fg, ["sleep 300"])

    def make_snap(self):
        other = self.tmp / "other"
        other.mkdir()
        return snapshot(
            window("two-panes", {"agent": agent("claude", "c-1", str(self.work)), "active": True},
                   {"cwd": str(other)}, index=0, active=True),
            window("codex", {"agent": agent("codex", "x-1", str(other))}, index=1),
            window("gone", {"cwd": "/does/not/exist"}, index=2),
        )

    def test_restore_into_new_session(self):
        sess, windows, target = icebox.restore(self.make_snap(), session="restored", force=True, quiet=True)
        self.assertEqual(sess, "restored")
        names = self.t("list-windows", "-t", "restored", "-F", "#{window_name}:#{window_panes}").splitlines()
        self.assertEqual(names, ["two-panes:2", "codex:1", "gone:1"])
        self.wait_for(lambda: len(self.logged()) >= 2)
        self.assertCountEqual(self.logged(), ["claude --resume c-1", "codex resume x-1"])
        # when an agent quits, the pane drops to a shell instead of closing
        self.t("send-keys", "-t", "restored:0.0", "C-c")
        self.wait_for(lambda: self.t("display-message", "-p", "-t", "restored:0.0",
                                     "#{pane_current_command}") == "sh")
        paths = self.t("list-panes", "-s", "-t", "restored", "-F", "#{pane_current_path}").splitlines()
        self.assertEqual(paths[0], str(self.work))
        self.assertEqual(paths[1], str(self.tmp / "other"))
        self.assertEqual(paths[3], str(icebox.HOME))  # missing folder falls back to home

    def test_restore_refuses_existing_session_name(self):
        with self.assertRaises(RuntimeError):
            icebox.restore(self.make_snap(), session="main", force=True, quiet=True)

    def test_restore_here_adds_windows_to_current_session(self):
        pane = self.t("display-message", "-p", "-t", "main:", "#{pane_id}")
        sess, windows, _ = icebox.restore(self.make_snap(), here_pane=pane, force=True, quiet=True)
        self.assertEqual(sess, "main")
        self.assertEqual(len(self.t("list-windows", "-t", "main").splitlines()), 4)
        self.assertEqual(self.t("list-sessions", "-F", "#{session_name}"), "main")

    def test_dry_run_changes_nothing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            icebox.restore(self.make_snap(), session="dry", dry_run=True, quiet=True)
        self.assertIn("new-session", out.getvalue())
        self.assertEqual(self.t("list-sessions", "-F", "#{session_name}"), "main")

    def test_auto_restore_runs_once_per_server(self):
        icebox.write_snapshot(self.make_snap())
        # don't scan the real processes on this machine for running sessions
        with mock.patch.object(icebox, "live_keys", lambda: set()):
            self.assertTrue(icebox.auto_restore_once(wait=5))
            self.assertFalse(icebox.auto_restore_once(wait=5))
        # agents-only: the window with no agent is left out
        self.assertEqual(len(self.t("list-windows", "-t", "main").splitlines()), 3)

    def test_auto_restore_skips_when_nothing_saved(self):
        self.assertFalse(icebox.auto_restore_once(wait=1))


if __name__ == "__main__":
    unittest.main()
