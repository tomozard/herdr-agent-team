"""Tests for the Rex transport (mocked `rex` CLI)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import hteam_core as core  # noqa: E402


class RexTransportTests(unittest.TestCase):
    def test_resolve_transport_explicit_and_env(self) -> None:
        self.assertEqual(core.resolve_transport("rex"), "rex")
        env = {"REX_BLOCK": "block:abc"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(core.resolve_transport("auto"), "rex")

    def test_herdr_env_wins_over_rex_block(self) -> None:
        env = {"REX_BLOCK": "block:abc", "HERDR_PANE_ID": "p1"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(core.resolve_transport("auto"), "tui")

    def test_open_new_session(self) -> None:
        calls: list[list[str]] = []

        def fake(args, rex=None):
            calls.append(args)
            if args[0] == "ls":
                return {"sessions": []}
            if args[0] == "new":
                return {
                    "session_id": "session:1",
                    "initial_windows": [{"window_id": "window:1", "block_ids": ["block:1"]}],
                }
            return {}

        with mock.patch.object(core, "rex_json", side_effect=fake):
            sess, win, blk = core.rex_open_tab_or_session("Team", "orchestrator", "/tmp", ["echo", "hi"])
        self.assertEqual((sess, win, blk), ("session:1", "window:1", "block:1"))
        new_call = next(c for c in calls if c[0] == "new")
        self.assertEqual(new_call[1], "Team")
        self.assertIn("--window", new_call)
        self.assertEqual(new_call[new_call.index("--") + 1 :], ["echo", "hi"])

    def test_open_existing_session_uses_run(self) -> None:
        calls: list[list[str]] = []

        def fake(args, rex=None):
            calls.append(args)
            if args[0] == "ls":
                return {"sessions": [{"session_id": "session:9", "label": "Team"}]}
            if args[0] == "run":
                return {"block_ids": ["block:7"], "window_id": "window:7"}
            return {}

        with mock.patch.object(core, "rex_json", side_effect=fake):
            sess, win, blk = core.rex_open_tab_or_session("Team", "manager-x", "/tmp", ["echo"])
        self.assertEqual((sess, win, blk), ("session:9", "window:7", "block:7"))
        run_call = next(c for c in calls if c[0] == "run")
        self.assertIn("session:9", run_call)

    def test_split_uses_controller_anchor_and_label(self) -> None:
        captured: dict = {}

        def fake(args, rex=None):
            captured["args"] = args
            return {"block_ids": ["block:2"]}

        with mock.patch.object(core, "rex_json", side_effect=fake):
            blk = core.rex_split_and_run("/tmp", ["echo"], target_block="block:ctl", label="coder-x")
        self.assertEqual(blk, "block:2")
        args = captured["args"]
        self.assertEqual(args[args.index("-b") + 1], "block:ctl")
        self.assertEqual(args[args.index("--label") + 1], "coder-x")
        self.assertIn("--focus=false", args)

    def test_send_message_cmd(self) -> None:
        cmd = core.rex_send_message_cmd("block:ctl", "[ACK] ok")
        self.assertIn("rex send -b block:ctl", cmd)
        self.assertIn("rex send-key -b block:ctl enter", cmd)


if __name__ == "__main__":
    unittest.main()
