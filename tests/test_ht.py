#!/usr/bin/env python3
"""Offline test suite for herdr-agent-team (ht)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))

import hteam_core as core  # noqa: E402


class TestHt(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.cfg_path = self.tmp_path / "config.json"
        self.registry_path = self.tmp_path / "workspace-registry.yaml"
        self.project_dir = self.tmp_path / "demo_repo"
        self.project_dir.mkdir(parents=True)
        self.registry_path.write_text(
            f"workspace_root: {self.tmp_path}\n"
            "projects:\n"
            "  demo-app:\n"
            "    name: demo-app\n"
            f"    path: {self.project_dir}\n"
            "    status: active\n"
            "    description: Demo project\n",
            encoding="utf-8",
        )
        self.stub_bin = self.tmp_path / "stub_bin"
        self.stub_bin.mkdir()
        self.call_log = self.tmp_path / "calls.log"
        self._make_stubs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_stubs(self) -> None:
        for cli in ("agy", "pi", "claude", "opencode", "codex", "freehand", "freehand-go", "git", "gh", "glab"):
            p = self.stub_bin / cli
            p.write_text(
                f"#!/usr/bin/env bash\nprintf '%s %s\\n' '{cli}' \"$*\" >> {self.call_log}\n",
                encoding="utf-8",
            )
            p.chmod(0o755)

        app = self.stub_bin / "herdr-app"
        app.write_text(
            f"""#!/usr/bin/env bash
printf 'herdr-app %s\\n' "$*" >> {self.call_log}
case "$1" in
  ls) printf '{{"spaces":[]}}' ;;
  do)
    case "$2" in
      space.new) printf '{{"space":"sp1","tab":"tb1","terminal":"t10"}}' ;;
      tab.new) printf '{{"tab":"tb2","terminal":"t11"}}' ;;
    esac
    ;;
esac
""",
            encoding="utf-8",
        )
        app.chmod(0o755)

        hc = self.stub_bin / "herdr-core"
        hc.write_text(
            f"""#!/usr/bin/env bash
printf 'hc %s\\n' "$*" >> {self.call_log}
case "$1" in
  run) printf '{{"address":"t20"}}' ;;
  label) printf '{{}}' ;;
esac
""",
            encoding="utf-8",
        )
        hc.chmod(0o755)

        herdr = self.stub_bin / "herdr"
        herdr.write_text(
            f"""#!/usr/bin/env bash
printf 'herdr %s\\n' "$*" >> {self.call_log}
case "$1 $2" in
  "status server")
    if [ "${{STUB_HERDR_RUNNING:-0}}" = "1" ]; then
      printf 'status: running\\n'
      exit 0
    fi
    printf 'status: not running\\n'
    exit 1
    ;;
  "workspace list")
    if [ -n "${{STUB_HERDR_WORKSPACES_JSON:-}}" ]; then
      printf '%s\\n' "$STUB_HERDR_WORKSPACES_JSON"
    else
      printf '{{"id":"1","result":{{"workspaces":[]}}}}\\n'
    fi
    ;;
  "workspace create")
    printf '{{"id":"2","result":{{"workspace":{{"workspace_id":"w1","label":"Herdr Team"}},"tab":{{"tab_id":"w1:t1","workspace_id":"w1"}},"root_pane":{{"pane_id":"w1:p1","tab_id":"w1:t1","workspace_id":"w1"}}}}}}\\n'
    ;;
  "tab list")
    if [ -n "${{STUB_HERDR_TABS_JSON:-}}" ]; then
      printf '%s\\n' "$STUB_HERDR_TABS_JSON"
    else
      printf '{{"id":"3","result":{{"tabs":[]}}}}\\n'
    fi
    ;;
  "tab create")
    printf '{{"id":"4","result":{{"tab":{{"tab_id":"w1:t2","workspace_id":"w1"}},"root_pane":{{"pane_id":"w1:p2","tab_id":"w1:t2","workspace_id":"w1"}}}}}}\\n'
    ;;
  "pane split")
    printf '{{"id":"5","result":{{"pane":{{"pane_id":"w2:p2","tab_id":"w2:t1","workspace_id":"w2"}}}}}}\\n'
    ;;
  *)
    printf '{{"id":"9","result":{{}}}}\\n'
    ;;
esac
""",
            encoding="utf-8",
        )
        herdr.chmod(0o755)

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PATH"] = f"{self.stub_bin}:{env.get('PATH', '')}"
        env["HT_CONFIG"] = str(self.cfg_path)
        env["HT_STATE_DIR"] = str(self.tmp_path / "state")
        env["HERDR_WORKSPACE_REGISTRY"] = str(self.registry_path)
        env["HERDR_APP_BIN"] = str(self.stub_bin / "herdr-app")
        env["HC_BIN"] = str(self.stub_bin / "herdr-core")
        env["HERDR_BIN_PATH"] = str(self.stub_bin / "herdr")
        return env

    def test_registry_fallback_parser(self) -> None:
        projects = core._parse_registry_fallback(self.registry_path.read_text(encoding="utf-8"))
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0]["slug"], "demo_app")
        self.assertEqual(projects[0]["path"], str(self.project_dir))

    def test_model_lock_and_blocked_models(self) -> None:
        cfg = core.load_config(self.cfg_path)
        cfg["blocked_models"] = ["claude-opus-*"]
        cfg["blocked_providers"] = ["antigravity"]
        cfg["roles"]["pm"] = {"runtime": "claude", "model": "sonnet", "locked": True}
        core.save_config(cfg, self.cfg_path)

        loaded = core.load_config(self.cfg_path)
        with self.assertRaises(ValueError):
            core.resolve_role_selection("coder", loaded, "claude", "claude-opus-4-6")
        with self.assertRaises(ValueError):
            core.resolve_role_selection("coder", loaded, "pi", "antigravity/gemini")
        with self.assertRaises(ValueError):
            core.resolve_role_selection("pm", loaded, "pi", "")

        rt, model = core.resolve_role_selection("pm", loaded, "", "")
        self.assertEqual((rt, model), ("claude", "sonnet"))

    def test_build_agent_argv_all_runtimes(self) -> None:
        for rt in core.SUPPORTED_RUNTIMES:
            argv, extra = core.build_agent_argv(
                role="coder",
                runtime=rt,
                model="test-model",
                label="coder-demo",
                cwd=str(self.project_dir),
                role_prompt="CODER PROMPT",
                initial_prompt="HELLO",
            )
            self.assertTrue(argv, f"empty argv for {rt}")
            if rt == "opencode":
                self.assertIn("OPENCODE_CONFIG_CONTENT", extra)
            if rt == "freehand":
                self.assertEqual(extra.get("FREEHAND_GO_MODEL"), "test-model")
                self.assertEqual(extra.get("FREEHAND_GO_SESSION"), "fh-coder-demo")
                self.assertEqual(argv[1:3], ["-p", "CODER PROMPT\n\nHELLO"])

    def test_freehand_long_lived_roles_use_resident(self) -> None:
        for role in ("orchestrator", "pm"):
            argv, extra = core.build_agent_argv(
                role=role,
                runtime="freehand",
                model="opencode-go/deepseek-v4-pro",
                label=role,
                cwd=str(self.project_dir),
                role_prompt="ROLE PROMPT",
                initial_prompt="BRIEF",
            )
            self.assertIn("--first", argv)
            self.assertEqual(argv[argv.index("--first") + 1], "ROLE PROMPT\n\nBRIEF")
            self.assertEqual(argv[argv.index("--model") + 1], "deepseek-v4-pro")
            self.assertNotIn("FREEHAND_GO_MODEL", extra)

    def test_freehand_runtime_strips_provider_prefix(self) -> None:
        _, extra = core.build_agent_argv(
            role="coder",
            runtime="freehand",
            model="opencode-go/deepseek-v4-pro",
            label="coder-demo",
            cwd=str(self.project_dir),
            role_prompt="CODER PROMPT",
        )
        self.assertEqual(extra.get("FREEHAND_GO_MODEL"), "deepseek-v4-pro")

    def test_end_to_end_stubbed_app_flow_fast_mode(self) -> None:
        env = self._env()

        # 1. Start Orchestrator with agy and Manager configured as codex
        p1 = subprocess.run(
            [str(BIN / "ht"), "start", "--runtime", "agy", "--manager-runtime", "codex", "--cwd", str(self.tmp_path)],
            env=env, capture_output=True, text=True, check=True,
        )
        d1 = json.loads(p1.stdout)
        self.assertEqual(d1["orchestrator_runtime"], "agy")
        self.assertEqual(d1["manager_runtime"], "codex")

        # 2. Orchestrator opens Manager pane for demo_app in `quick` mode using codex
        env["HERDR_MANAGER_RUNTIME"] = "codex"
        p2 = subprocess.run(
            [str(BIN / "hteam-open-project"), "demo_app", "--controller", "t10", "--mode", "quick"],
            env=env, capture_output=True, text=True, check=True,
        )
        d2 = json.loads(p2.stdout)
        self.assertEqual(d2["space"], "demo_app")
        self.assertEqual(d2["tab"], "manager-demo_app")
        self.assertEqual(d2["runtime"], "codex")
        self.assertEqual(d2["mode"], "quick")

        # 3. Manager spawns Coder in quick mode (also verify legacy aliases fast->quick, reviewed->fix)
        brief = self.tmp_path / "coder-brief.md"
        brief.write_text("Change button color\n", encoding="utf-8")
        p3 = subprocess.run(
            [str(BIN / "hteam-spawn"), "coder", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "fast", "--runtime", "pi"],
            env=env, capture_output=True, text=True, check=True,
        )
        d3 = json.loads(p3.stdout)
        self.assertEqual(d3["mode"], "quick")
        self.assertEqual(d3["runtime"], "pi")
        self.assertEqual(d3["terminal"], "t20")

        # Verify reviewer is blocked in quick mode, allowed in fix/implement; coder is blocked in explore mode
        p4 = subprocess.run(
            [str(BIN / "hteam-spawn"), "reviewer", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "quick", "--dry-run"],
            env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(p4.returncode, 0)

        p4b = subprocess.run(
            [str(BIN / "hteam-spawn"), "reviewer", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "fix", "--dry-run"],
            env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(p4b.stdout)["mode"], "fix")

        p5 = subprocess.run(
            [str(BIN / "hteam-spawn"), "coder", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "explore", "--dry-run"],
            env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(p5.returncode, 0)

        p6 = subprocess.run(
            [str(BIN / "hteam-spawn"), "tester", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "implement", "--dry-run"],
            env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(p6.stdout)["mode"], "implement")

        # Verify explore blocks documenter for repository writes, but permits scoped Vault writes
        p7_repo_doc = subprocess.run(
            [str(BIN / "hteam-spawn"), "documenter", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "t11", "--mode", "explore", "--dry-run"],
            env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(p7_repo_doc.returncode, 0)
        self.assertIn("requires --knowledge-source vault", p7_repo_doc.stderr)

        vault_dir = self.tmp_path / "vault_explore"
        core.init_vault(str(vault_dir))
        p7_vault_doc = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "documenter",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t11",
                "--mode",
                "explore",
                "--knowledge-source",
                "vault",
                "--vault-path",
                str(vault_dir),
                "--vault-write-scope",
                "projects/demo_app/explore.md",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(p7_vault_doc.stdout)["mode"], "explore")

    def test_pm_can_read_git_uat_and_gh_glab_but_cannot_mutate(self) -> None:
        env = self._env()
        env["HERDR_AGENT_ROLE"] = "pm"
        env["HERDR_REPO_MODE"] = "read_only"
        env["HERDR_REAL_GIT"] = str(self.stub_bin / "git")
        env["HERDR_REAL_GH"] = str(self.stub_bin / "gh")
        env["HERDR_REAL_GLAB"] = str(self.stub_bin / "glab")

        guard_git = str(BIN / "guard-bin" / "git")
        guard_gh = str(BIN / "guard-bin" / "gh")
        guard_glab = str(BIN / "guard-bin" / "glab")

        for allowed_git in (
            ["status", "--short"],
            ["log", "-n", "5", "--oneline"],
            ["merge-base", "--is-ancestor", "HEAD", "origin/uat"],
            ["fetch", "origin", "uat"],
            ["branch", "-a", "--contains", "HEAD"],
        ):
            r = subprocess.run([guard_git] + allowed_git, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"expected allowed git {allowed_git}: {r.stderr}")

        for blocked_git in (
            ["commit", "-m", "nope"],
            ["push", "origin", "uat"],
            ["checkout", "uat"],
            ["fetch", "origin", "uat:main"],
        ):
            r = subprocess.run([guard_git] + blocked_git, env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, f"expected blocked git {blocked_git}")

        self.assertEqual(subprocess.run([guard_gh, "pr", "list"], env=env).returncode, 0)
        self.assertNotEqual(subprocess.run([guard_gh, "pr", "merge", "1"], env=env, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([guard_glab, "mr", "list"], env=env).returncode, 0)
        self.assertNotEqual(subprocess.run([guard_glab, "mr", "merge", "1"], env=env, capture_output=True).returncode, 0)


    def test_discover_and_pick_models_respects_blocks(self) -> None:
        from unittest import mock

        cfg = core.load_config(self.cfg_path)
        cfg["blocked_models"] = ["claude-opus-*", "opus"]
        agy_models = core.discover_models("agy", cfg)
        self.assertIn("gemini-3.8-flash-medium", agy_models)
        claude_models = core.discover_models("claude", cfg)
        self.assertIn("sonnet", claude_models)
        self.assertIn("opus", claude_models)

        with mock.patch("builtins.input", side_effect=["1"]):
            picked = core.interactive_pick_model("agy", cfg=cfg)
        self.assertEqual(picked, "gemini-3.8-flash-medium")

        with mock.patch("builtins.input", side_effect=["opus", "1"]):
            picked_claude = core.interactive_pick_model("claude", cfg=cfg)
        self.assertNotEqual(picked_claude, "opus")

    def test_parse_agy_models_output_live_formats(self) -> None:
        table_out = (
            "Available models:\n"
            "  gemini-4-neon-medium       Gemini 4 Neon (Medium)\n"
            "  gemini-4-carbon-medium     Gemini 4 Carbon (Medium)\n"
            "  gemini-4-hydrogen-medium   Gemini 4 Hydrogen (Medium)\n"
            "  orchestrator               Orchestrator\n"
            "  claude-opus-5-5            Claude Opus 5.5\n"
            "  claude-sonnet-5-5          Claude Sonnet 5.5\n"
        )
        parsed = core._parse_agy_models_output(table_out)
        self.assertEqual(
            parsed,
            [
                "gemini-4-neon-medium",
                "gemini-4-carbon-medium",
                "gemini-4-hydrogen-medium",
                "orchestrator",
                "claude-opus-5-5",
                "claude-sonnet-5-5",
            ],
        )
        json_out = json.dumps({"models": [{"id": "gemini-4-neon"}, {"id": "claude-sonnet-5-5"}]})
        self.assertEqual(core._parse_agy_models_output(json_out), ["gemini-4-neon", "claude-sonnet-5-5"])

    def test_pi_filters_disconnected_providers(self) -> None:
        from unittest import mock

        fake_settings = {
            "enabledModels": [
                "tencent/glm-5.3",
                "alibaba-token-intl/qwen3.8-max",
                "opencode-go/deepseek-v4.1-flash",
                "kiro/claude-sonnet-5-5",
            ]
        }
        with (
            mock.patch.object(
                core,
                "_pi_connected_models_and_providers",
                return_value=(
                    ["opencode-go/deepseek-v4.1-flash", "kiro/claude-sonnet-5-5", "kiro/claude-haiku-5-5", "kiro/grok-4-7"],
                    {"opencode-go", "kiro"},
                ),
            ),
            mock.patch.object(core, "_read_json_safe", return_value=fake_settings),
        ):
            pi_models = core.discover_models("pi", {})
        self.assertEqual(
            pi_models,
            ["opencode-go/deepseek-v4.1-flash", "kiro/claude-sonnet-5-5", "kiro/claude-haiku-5-5", "kiro/grok-4-7"],
        )

    def test_interactive_model_filter_slash(self) -> None:
        from unittest import mock

        cfg = {"models_catalog": {"pi": ["opencode-go/deepseek-v4.1-flash", "kiro/claude-haiku-5-5", "kiro/grok-4-7"]}}
        with mock.patch("builtins.input", side_effect=["/kiro", "2"]):
            picked = core.interactive_pick_model("pi", cfg=cfg)
        self.assertEqual(picked, "kiro/grok-4-7")

    def test_specialist_role_defaults(self) -> None:
        cfg = core.load_config(self.cfg_path)
        expected = {
            "refactor": ("pi", "kiro/claude-haiku-5-5"),
            "researcher": ("agy", "gemini-4-hydrogen-medium"),
            "investigator": ("claude", "sonnet"),
            "documenter": ("pi", "opencode-go/deepseek-v4.1-flash"),
            "sa": ("claude", "opus"),
        }
        for role, pair in expected.items():
            self.assertEqual(core.resolve_role_selection(role, cfg), pair)
            prompt = core.load_role_prompt(role)
            self.assertTrue(len(prompt) > 40, f"missing detailed role prompt for {role}")

    def test_shutdown_closes_team_panels_keeps_user_space(self) -> None:
        env = self._env()
        app = self.stub_bin / "herdr-app"
        app.write_text(
            f"""#!/usr/bin/env bash
printf 'herdr-app %s\\n' "$*" >> {self.call_log}
case "$1" in
  ls)
    printf '{{"spaces":[{{"id":"sp_home","name":"~","tabs":[{{"id":"tb_home","name":"Python","terminals":[{{"terminal":"t_home"}}]}}]}},{{"id":"sp_ctrl","name":"Herdr Team","tabs":[{{"id":"tb_orch","name":"orchestrator","terminals":[{{"terminal":"t10"}}]}}]}},{{"id":"sp_proj","name":"ap_workathon","tabs":[{{"id":"tb_pm","name":"manager-ap_workathon","terminals":[{{"terminal":"t11"}}]}}]}}]}}'
    ;;
  do) printf '{{}}' ;;
esac
""",
            encoding="utf-8",
        )
        app.chmod(0o755)
        env["HT_STATE_DIR"] = str(self.tmp_path / "state")

        res = subprocess.run(
            [str(BIN / "ht"), "stop"],
            env=env, capture_output=True, text=True, check=True,
        )
        out = json.loads(res.stdout)
        self.assertEqual(out["closed"], ["ap_workathon", "Herdr Team"])
        calls = self.call_log.read_text(encoding="utf-8")
        self.assertIn('space.close {"id": "sp_proj", "confirmed": true}', calls)
        self.assertIn('space.close {"id": "sp_ctrl", "confirmed": true}', calls)
        self.assertNotIn("sp_home", calls)

    def test_config_save_and_reset_flow(self) -> None:
        env = self._env()
        cfg = core.load_config(self.cfg_path)
        cfg["roles"]["orchestrator"].update({"runtime": "agy", "model": "gemini-4-hydrogen-medium"})
        cfg["roles"]["pm"].update({"runtime": "pi", "model": "kiro/claude-sonnet-5-5"})
        core.save_config(cfg, self.cfg_path)

        # Running `start --dry-run` now resolves saved defaults with zero flags/prompts.
        p_start = subprocess.run(
            [str(BIN / "ht"), "start", "--dry-run", "--cwd", str(self.tmp_path)],
            env=env, capture_output=True, text=True, check=True,
        )
        data = json.loads(p_start.stdout)
        self.assertEqual(data["orchestrator"], {"runtime": "agy", "model": "gemini-4-hydrogen-medium"})
        self.assertEqual(data["manager_default"], {"runtime": "pi", "model": "kiro/claude-sonnet-5-5"})

        # `config --reset` sets both back to `ask`.
        subprocess.run(
            [str(BIN / "ht"), "config", "--reset"],
            env=env, capture_output=True, text=True, check=True,
        )
        after = core.load_config(self.cfg_path)
        self.assertEqual(after["roles"]["orchestrator"]["runtime"], "ask")
        self.assertEqual(after["roles"]["pm"]["runtime"], "ask")

    def test_decision_model_all_five_providers_and_fallbacks(self) -> None:
        from unittest import mock

        class FakeResp:
            def __init__(self, body: dict) -> None:
                self._raw = json.dumps(body).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        cases = [
            ("opencode", "deepseek-v4.1-flash-free", "", {"choices": [{"message": {"content": '{"mode":"explore","confidence":0.92}'}}]}, "explore"),
            ("openai", "gpt-6-luna", "sk-test", {"answers": [{"choice": "fix", "confidence": 0.88}]}, "fix"),
            ("gemini", "gemini-decision-1", "AIza-test", {"answers": {"mode": {"choice": "implement", "confidence": 0.95}}}, "implement"),
            ("jev", "jev-1.14.0", "jev-test", {"answers": {"mode": {"choice": "quick", "confidence": 0.91}}}, "quick"),
            ("subq", "subq-snap-1.3", "subq-test", {"answers": {"mode": {"choice": "implement", "confidence": 0.87}}}, "implement"),
        ]

        for provider, model, key, resp_body, expected_mode in cases:
            cfg = core.load_config(self.cfg_path)
            cfg["decision_model"] = {
                "provider": provider,
                "model": model,
                "api_key": key,
                "confidence_threshold": 0.65,
                "fallback_mode": "quick",
            }
            with mock.patch("urllib.request.urlopen", return_value=FakeResp(resp_body)):
                out = core.decide_project_mode("Add billing dashboard", cfg)
            self.assertEqual(out["mode"], expected_mode, f"provider={provider}")
            self.assertFalse(out["fallback"], f"provider={provider}")

        # Low confidence triggers fallback
        cfg_low = core.load_config(self.cfg_path)
        cfg_low["decision_model"] = {
            "provider": "subq",
            "model": "subq-snap-1.3",
            "api_key": "subq-test",
            "confidence_threshold": 0.80,
            "fallback_mode": "quick",
        }
        with mock.patch(
            "urllib.request.urlopen",
            return_value=FakeResp({"answers": {"mode": {"choice": "implement", "confidence": 0.42}}}),
        ):
            out_low = core.decide_project_mode("Unclear request", cfg_low)
        self.assertTrue(out_low["fallback"])
        self.assertEqual(out_low["mode"], "quick")

        # Missing API key triggers safe fallback
        cfg_nokey = core.load_config(self.cfg_path)
        cfg_nokey["decision_model"] = {"provider": "subq", "model": "subq-snap-1.3", "fallback_mode": "quick"}
        with mock.patch.dict(os.environ, {}, clear=True):
            out_nokey = core.decide_project_mode("Check merge status", cfg_nokey)
        self.assertTrue(out_nokey["fallback"])
        self.assertEqual(out_nokey["mode"], "quick")

        # CLI `hteam-decide` + `hteam-open-project --mode auto`
        env = self._env()
        p_dec = subprocess.run(
            [str(BIN / "hteam-decide"), "--task", "Check UAT merge"],
            env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(p_dec.stdout)["mode"], "fix")

        p_open = subprocess.run(
            [str(BIN / "hteam-open-project"), "demo_app", "--controller", "t10", "--mode", "auto", "--runtime", "pi", "--dry-run"],
            env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(p_open.stdout)["mode"], "auto")

    def test_opencode_multi_model_protocol_routing_and_discovery(self) -> None:
        from unittest import mock

        class FakeResp:
            def __init__(self, body: dict) -> None:
                self._raw = json.dumps(body).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 1. Protocol auto-routing inside OpenCode Console
        self.assertEqual(
            core._resolve_opencode_target("jev-1.13-free", ""),
            ("systemone", "https://opencode.ai/inference/systemone/v1/systemone", "jev-1.13-free"),
        )
        self.assertEqual(
            core._resolve_opencode_target("jev-1.14", ""),
            ("systemone", "https://opencode.ai/inference/systemone/v1/systemone", "jev-1.14"),
        )
        self.assertEqual(
            core._resolve_opencode_target("gemini-decision-1", ""),
            ("systemone", "https://opencode.ai/inference/systemone/v1/systemone", "gemini-decision-1"),
        )
        self.assertEqual(
            core._resolve_opencode_target("gpt-6-luna-decision", ""),
            ("systemone", "https://opencode.ai/inference/systemone/v1/systemone", "gpt-6-luna-decision"),
        )
        self.assertEqual(
            core._resolve_opencode_target("claude-sonnet-5-5", ""),
            ("anthropic_messages", "https://opencode.ai/zen/v1/messages", "claude-sonnet-5-5"),
        )
        self.assertEqual(
            core._resolve_opencode_target("opencode/deepseek-v4.1-flash-free", ""),
            ("openai_chat", "https://opencode.ai/zen/v1/chat/completions", "deepseek-v4.1-flash-free"),
        )

        # 2. End-to-end mocked OpenCode routing for decision model + Claude messages + live catalog
        cfg = core.load_config(self.cfg_path)
        cfg["decision_model"] = {"provider": "opencode", "model": "jev-1.14", "api_key": "oc_sk_test"}
        with mock.patch(
            "urllib.request.urlopen",
            return_value=FakeResp({"answers": {"mode": {"choice": "fix", "confidence": 0.93}}}),
        ):
            r_sys = core.decide_project_mode("Refactor login flow", cfg)
        self.assertEqual(r_sys["protocol"], "systemone")
        self.assertEqual(r_sys["endpoint"], "https://opencode.ai/inference/systemone/v1/systemone")
        self.assertEqual(r_sys["mode"], "fix")

        cfg["decision_model"] = {"provider": "opencode", "model": "claude-sonnet-5-5", "api_key": "oc_sk_test"}
        with mock.patch(
            "urllib.request.urlopen",
            return_value=FakeResp({"content": [{"type": "text", "text": '{"mode":"implement","confidence":0.9}'}]}),
        ):
            r_msg = core.decide_project_mode("Build billing module", cfg)
        self.assertEqual(r_msg["protocol"], "anthropic_messages")
        self.assertEqual(r_msg["mode"], "implement")

        with (
            mock.patch(
                "urllib.request.urlopen",
                return_value=FakeResp({"data": [{"id": "opencode/big-pickle"}, {"id": "gemini-decision-1"}]}),
            ),
            mock.patch.object(core, "discover_models", return_value=[]),
        ):
            oc_list = core.discover_opencode_zen_models(cfg)
        self.assertIn("big-pickle", oc_list)
        self.assertIn("gemini-decision-1", oc_list)

    def test_install_symlink_short_command(self) -> None:
        env = self._env()
        link_dir = self.tmp_path / "user_bin"
        subprocess.run(
            [str(BIN / "ht"), "install", "--dir", str(link_dir)],
            env=env, check=True, capture_output=True, text=True,
        )
        ht = link_dir / "ht"
        self.assertTrue(ht.is_symlink())
        res = subprocess.run([str(ht), "check"], env=env, capture_output=True, text=True, check=True)
        self.assertIn("Herdr Agent Team", res.stdout)

        # --plugin-shim resolves dynamically from HERDR_CONFIG_DIR/plugins.json
        shim_dir = self.tmp_path / "shim_bin"
        herdr_cfg = self.tmp_path / "herdr_cfg"
        herdr_cfg.mkdir(parents=True)
        (herdr_cfg / "plugins.json").write_text(
            json.dumps(
                [
                    {
                        "plugin_id": "herdr.agent-team",
                        "plugin_root": str(ROOT),
                        "source": {"resolved_commit": "deadbeef1234"},
                    }
                ]
            ),
            encoding="utf-8",
        )
        subprocess.run(
            [str(BIN / "ht"), "install", "--dir", str(shim_dir), "--plugin-shim"],
            env=env, check=True, capture_output=True, text=True,
        )
        shim_ht = shim_dir / "ht"
        self.assertFalse(shim_ht.is_symlink())
        shim_env = dict(env)
        shim_env["HERDR_CONFIG_DIR"] = str(herdr_cfg)
        shim_res = subprocess.run([str(shim_ht), "check"], env=shim_env, capture_output=True, text=True, check=True)
        self.assertIn("ht_bin:", shim_res.stdout)
        self.assertIn("deadbee", shim_res.stdout)

    def test_plugin_env_dirs_precedence(self) -> None:
        from unittest import mock

        plugin_cfg_dir = self.tmp_path / "plugin_cfg"
        plugin_state_dir = self.tmp_path / "plugin_state"
        with mock.patch.dict(
            os.environ,
            {
                "HERDR_PLUGIN_CONFIG_DIR": str(plugin_cfg_dir),
                "HERDR_PLUGIN_STATE_DIR": str(plugin_state_dir),
            },
            clear=False,
        ):
            for k in ("HT_CONFIG", "HT_STATE_DIR", "HTEAM_LITE_CONFIG", "HTEAM_LITE_STATE_DIR"):
                os.environ.pop(k, None)
            self.assertEqual(core.default_config_path(), plugin_cfg_dir / "config.json")
            self.assertEqual(core.default_state_dir(), plugin_state_dir)
            cfg = core.load_config()
            cfg["space_name"] = "Plugin Space"
            core.save_config(cfg)
            self.assertTrue((plugin_cfg_dir / "config.json").is_file())
            self.assertEqual(core.load_config()["space_name"], "Plugin Space")
            core.record_tracked_space("w9", "Plugin Space", "control", transport="tui")
            self.assertTrue((plugin_state_dir / "sessions.json").is_file())
            self.assertEqual(core.load_tracked_space_entries()["w9"]["transport"], "tui")

    def test_resolve_transport(self) -> None:
        from unittest import mock

        base = {
            "HERDR_BIN_PATH": str(self.stub_bin / "herdr"),
            "HERDR_APP_BIN": str(self.stub_bin / "herdr-app"),
            "HC_BIN": str(self.stub_bin / "herdr-core"),
            "STUB_HERDR_RUNNING": "0",
        }
        with mock.patch.dict(os.environ, base, clear=False):
            for k in ("HERDR_PANE_ID", "HERDR_WORKSPACE_ID", "HERDR_PLUGIN_ROOT", "HC_TERMINAL_ID", "HERDR_TEAM_TRANSPORT"):
                os.environ.pop(k, None)
            self.assertEqual(core.resolve_transport("tui"), "tui")
            self.assertEqual(core.resolve_transport("app"), "app")
            self.assertEqual(core.resolve_transport("auto"), "app")
            os.environ["STUB_HERDR_RUNNING"] = "1"
            self.assertEqual(core.resolve_transport("auto"), "tui")
            os.environ["STUB_HERDR_RUNNING"] = "0"
            os.environ["HERDR_PANE_ID"] = "w1:p1"
            self.assertEqual(core.resolve_transport("auto"), "tui")
            os.environ.pop("HERDR_PANE_ID", None)
            os.environ["HC_TERMINAL_ID"] = "t1"
            self.assertEqual(core.resolve_transport("auto"), "app")

    def test_tui_transport_e2e_and_shutdown(self) -> None:
        env = self._env()
        env["HERDR_TEAM_TRANSPORT"] = "tui"
        env["STUB_HERDR_RUNNING"] = "1"

        res_start = subprocess.run(
            [str(BIN / "ht"), "start", "--runtime", "claude", "--manager-runtime", "pi", "--transport", "tui"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        start_data = json.loads(res_start.stdout)
        self.assertEqual(start_data["transport"], "tui")
        self.assertEqual(start_data["workspace_id"], "w1")
        self.assertEqual(start_data["pane_id"], "w1:p1")

        res_open = subprocess.run(
            [str(BIN / "hteam-open-project"), "demo_app", "--controller", "w1:p1", "--mode", "fix", "--runtime", "pi", "--transport", "tui", "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        open_data = json.loads(res_open.stdout)
        self.assertEqual(open_data["transport"], "tui")
        self.assertIn("--transport tui", " ".join(open_data["argv"]))

        brief = self.tmp_path / "tui_coder_brief.md"
        brief.write_text("Fix CSS alignment", encoding="utf-8")
        res_spawn = subprocess.run(
            [str(BIN / "hteam-spawn"), "coder", str(brief), "--project", "demo_app", "--cwd", str(self.project_dir), "--controller", "w2:p1", "--mode", "fix", "--transport", "tui"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        spawn_data = json.loads(res_spawn.stdout)
        self.assertEqual(spawn_data["transport"], "tui")
        self.assertEqual(spawn_data["pane_id"], "w2:p2")

        env["STUB_HERDR_WORKSPACES_JSON"] = json.dumps(
            {"id": "1", "result": {"workspaces": [{"workspace_id": "w1", "label": "Herdr Team"}, {"workspace_id": "w2", "label": "demo_app"}]}}
        )
        env["STUB_HERDR_TABS_JSON"] = json.dumps(
            {"id": "3", "result": {"tabs": [{"tab_id": "w2:t1", "workspace_id": "w2", "label": "manager-demo_app"}]}}
        )
        res_stop = subprocess.run(
            [str(BIN / "ht"), "stop", "--transport", "tui"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        stop_data = json.loads(res_stop.stdout)
        self.assertEqual(stop_data["transport"], "tui")
        self.assertIn("demo_app", stop_data["closed"])
        self.assertIn("Herdr Team", stop_data["closed"])

        calls = self.call_log.read_text(encoding="utf-8")
        self.assertIn("herdr workspace create", calls)
        self.assertIn("herdr pane split --direction right", calls)
        self.assertIn("herdr workspace close w1", calls)
        self.assertIn("herdr workspace close w2", calls)

    def test_herdr_plugin_manifest_and_entrypoints(self) -> None:
        manifest = ROOT / "herdr-plugin.toml"
        self.assertTrue(manifest.is_file())
        text = manifest.read_text(encoding="utf-8")
        for needle in (
            'id = "herdr.agent-team"',
            'min_herdr_version = "',
            'platforms = ["macos", "linux"]',
            "[[build]]",
            'command = ["bin/ht", "install", "--plugin-shim"]',
            "[[actions]]",
            "[[panes]]",
            'id = "start-team"',
            'id = "orchestrator"',
            'id = "configure"',
        ):
            self.assertIn(needle, text)
        for script in ("hteam-pane", "hteam-action", "hteam-run-pane", "hteam-shutdown", "ht"):
            p = BIN / script
            self.assertTrue(p.is_file() and os.access(p, os.X_OK), f"missing executable: {p}")

    def test_vault_init_status_and_scope_validation(self) -> None:
        env = self._env()
        vault_dir = self.tmp_path / "vault"
        res_init = subprocess.run(
            [str(BIN / "ht"), "vault", "init", "--vault-path", str(vault_dir)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        init_data = json.loads(res_init.stdout)
        self.assertEqual(init_data["created_log"], "yes")
        self.assertEqual((vault_dir / "log.md").read_text(encoding="utf-8"), "# Update Log\n")

        res_status = subprocess.run(
            [str(BIN / "ht"), "vault", "status"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        status_data = json.loads(res_status.stdout)
        self.assertTrue(status_data["vault_exists"])
        self.assertTrue(status_data["activity_log_exists"])

        note_dir = vault_dir / "notes"
        note_dir.mkdir()
        note_file = note_dir / "arch.md"
        note_file.write_text("---\ntype: note\n---\n# Arch\n", encoding="utf-8")

        self.assertEqual(core.validate_vault_read_scope(str(vault_dir), "notes/arch.md"), str(note_file.resolve()))
        with self.assertRaises(ValueError):
            core.validate_vault_read_scope(str(vault_dir), ".")
        with self.assertRaises(ValueError):
            core.validate_vault_read_scope(str(vault_dir), "../outside.md")
        with self.assertRaises(ValueError):
            core.validate_vault_read_scope(str(vault_dir), "notes/missing.md")

        self.assertEqual(
            core.validate_vault_write_scope(str(vault_dir), "notes/new_doc.md", str(vault_dir / "log.md")),
            str((note_dir / "new_doc.md").resolve()),
        )
        self.assertEqual(
            core.validate_vault_write_scope(str(vault_dir), "", str(vault_dir / "log.md")),
            str((vault_dir / "log.md").resolve()),
        )
        with self.assertRaises(ValueError):
            core.validate_vault_write_scope(str(vault_dir), "../escape.md")
        with self.assertRaises(ValueError):
            core.validate_vault_write_scope(str(vault_dir), "notes/bad.py")
        with self.assertRaises(ValueError):
            core.validate_vault_write_scope(str(vault_dir), "stray-root-note.md", str(vault_dir / "log.md"))

    def test_spawn_vault_read_and_write_enforcement(self) -> None:
        env = self._env()
        vault_dir = self.tmp_path / "vault"
        core.init_vault(str(vault_dir))
        note = vault_dir / "topics" / "auth.md"
        note.parent.mkdir(parents=True)
        note.write_text("---\ntype: note\n---\nAuth notes\n", encoding="utf-8")

        brief = self.tmp_path / "vault_brief.md"
        brief.write_text("Inspect auth notes or update log.", encoding="utf-8")

        res_inv = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "investigator",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t11",
                "--mode",
                "explore",
                "--vault-path",
                str(vault_dir),
                "--knowledge-source",
                "vault",
                "--vault-read-scope",
                "topics/auth.md",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        inv_data = json.loads(res_inv.stdout)
        self.assertEqual(inv_data["knowledge_source"], "vault")
        self.assertEqual(inv_data["vault_read_scope"], str(note.resolve()))
        self.assertIn("HERDR_VAULT_READ_SCOPE=" + str(note.resolve()), inv_data["argv"])

        res_doc = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "documenter",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t11",
                "--mode",
                "fix",
                "--vault-path",
                str(vault_dir),
                "--knowledge-source",
                "vault",
                "--vault-write-scope",
                "log.md",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        doc_data = json.loads(res_doc.stdout)
        self.assertEqual(doc_data["knowledge_source"], "vault")
        self.assertEqual(doc_data["vault_write_scope"], str((vault_dir / "log.md").resolve()))
        self.assertIn("HERDR_VAULT_WRITE_SCOPE=" + str((vault_dir / "log.md").resolve()), doc_data["argv"])

        bad_role = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "coder",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t11",
                "--mode",
                "fix",
                "--vault-path",
                str(vault_dir),
                "--knowledge-source",
                "vault",
                "--vault-read-scope",
                "topics/auth.md",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad_role.returncode, 2)

        missing_src = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "investigator",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t11",
                "--mode",
                "explore",
                "--vault-path",
                str(vault_dir),
                "--vault-read-scope",
                "topics/auth.md",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(missing_src.returncode, 2)

    def test_workspace_root_and_project_registration(self) -> None:
        env = self._env()
        custom_ws = self.tmp_path / "custom_ws"
        proj_a = custom_ws / "service-a"
        proj_b = custom_ws / "group" / "service-b"
        (proj_a / ".git").mkdir(parents=True)
        (proj_b / ".git").mkdir(parents=True)

        # Save workspace_root in config and verify registry + vault paths follow it when empty
        cfg = core.load_config(self.cfg_path)
        cfg["workspace_root"] = str(custom_ws)
        core.save_config(cfg, self.cfg_path)
        env.pop("HERDR_WORKSPACE_REGISTRY", None)

        resolved_reg = core.resolve_registry_path(cfg)
        self.assertEqual(resolved_reg, custom_ws / ".agents" / "workspace-registry.yaml")
        vault_path, _ = core.resolve_vault_paths(cfg)
        self.assertEqual(vault_path, str(custom_ws / "vault"))

        # Seed existing registry with nested clickup/repos metadata and confirm add/remove preserves it
        resolved_reg.parent.mkdir(parents=True)
        resolved_reg.write_text(
            f"workspace_root: {custom_ws}\n"
            "projects:\n"
            "  legacy-app:\n"
            "    name: legacy-app\n"
            f"    path: {self.project_dir}\n"
            "    description: Legacy app\n"
            "    status: active\n"
            "    clickup:\n"
            "      list_id: '12345'\n"
            "    repos:\n"
            "      api:\n"
            f"        path: {self.project_dir}/api\n",
            encoding="utf-8",
        )

        # Scan & register all discovered git repos
        res_scan = subprocess.run(
            [str(BIN / "ht"), "projects", "scan", "--all"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        scan_data = json.loads(res_scan.stdout)
        self.assertEqual(len(scan_data["projects"]), 2)

        # Register extra folder via `ht register`
        manual_proj = self.tmp_path / "manual_proj"
        manual_proj.mkdir()
        subprocess.run(
            [str(BIN / "ht"), "register", str(manual_proj), "--name", "Manual Tool", "--description", "Helper CLI"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

        listed = core.parse_workspace_registry(resolved_reg)
        slugs = {p["slug"]: p for p in listed}
        self.assertIn("legacy_app", slugs)
        self.assertIn("service_a", slugs)
        self.assertIn("service_b", slugs)
        self.assertIn("manual_tool", slugs)
        # Ensure legacy_app's original path wasn't clobbered by nested repos.api.path & clickup block remains
        self.assertEqual(slugs["legacy_app"]["path"], str(self.project_dir))
        raw_yaml = resolved_reg.read_text(encoding="utf-8")
        self.assertIn("list_id: '12345'", raw_yaml)

        # Remove manual_tool via CLI
        subprocess.run(
            [str(BIN / "ht"), "projects", "remove", "manual_tool"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        after_slugs = {p["slug"] for p in core.parse_workspace_registry(resolved_reg)}
        self.assertNotIn("manual_tool", after_slugs)
        self.assertIn("legacy_app", after_slugs)

    def test_config_back_navigation_and_pm_vault_search(self) -> None:
        from unittest import mock

        cfg = core.load_config(self.cfg_path)
        # 1. `interactive_pick_runtime(..., allow_back=True)` returns None cleanly on `b`,
        # and pressing `b` inside model selection returns back to runtime menu.
        with mock.patch("builtins.input", side_effect=["b"]):
            self.assertIsNone(core.interactive_pick_runtime("Pick", "pi", allow_back=True, cfg=cfg))

        with mock.patch("builtins.input", side_effect=["pi", "b", "claude", "1"]):
            picked = core.interactive_pick_runtime("Pick", "pi", allow_back=True, cfg=cfg)
        self.assertIsNotNone(picked)
        self.assertEqual(picked[0], "claude")

        # 2. `ht config` supports `b` in submenus, `x` to exit without saving, and tolerates stray non-UTF-8 stdin bytes.
        env = self._env()
        p_cfg = subprocess.run(
            [str(BIN / "ht"), "config"],
            input=b"\x81\xb8m\nb\nx\n",
            env=env,
            capture_output=True,
            check=True,
        )
        self.assertIn("Exited without saving", p_cfg.stdout.decode("utf-8", "replace"))

        # 3. `ht vault list` + `ht vault search` + PM brief includes Vault structure & search hints.
        vault_dir = self.tmp_path / "vault"
        core.init_vault(str(vault_dir))
        arch = vault_dir / "architecture" / "login_flow.md"
        arch.parent.mkdir(parents=True)
        arch.write_text("---\ntype: architecture\n---\n# Login Flow\nUses OAuth2 PKCE.\n", encoding="utf-8")
        (vault_dir / "log.md").write_text("# Update Log\n\n## 2026-12-08\n- Updated [[login_flow]] PKCE notes.\n", encoding="utf-8")

        res_list = subprocess.run(
            [str(BIN / "ht"), "vault", "list", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        entries = json.loads(res_list.stdout)["entries"]
        self.assertIn("architecture/", entries)
        self.assertIn("architecture/login_flow.md", entries)
        self.assertIn("log.md", entries)

        res_search = subprocess.run(
            [str(BIN / "ht"), "vault", "search", "PKCE", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        hits = json.loads(res_search.stdout)["hits"]
        self.assertGreaterEqual(len(hits), 2)
        self.assertTrue(any("login_flow.md" in h["file"] for h in hits))

        # PM brief includes Vault layout and direct search instructions.
        p_open = subprocess.run(
            [str(BIN / "hteam-open-project"), "demo_app", "--controller", "t10", "--mode", "explore", "--vault-path", str(vault_dir), "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        open_data = json.loads(p_open.stdout)
        joined = " ".join(open_data["argv"])
        self.assertIn("architecture/login_flow.md", joined)
        self.assertIn("vault search", joined)
        self.assertNotIn("never read/scan", joined)
        # PM role prompt and startup brief enforce right-sized parallelism, pipeline scheduling, and worktree cleanup.
        pm_prompt = core.load_role_prompt("pm").lower()
        self.assertIn("never over-spawn", pm_prompt)
        self.assertIn("verification pipeline", pm_prompt)
        self.assertIn("turnaround time", pm_prompt)
        self.assertIn("worktree cleanup", pm_prompt)
        self.assertIn("without waiting for human approval", pm_prompt)
        self.assertIn("never sleep or poll for results", pm_prompt)
        self.assertIn("right-sized autonomous parallelism", joined.lower())
        self.assertIn("without waiting for approval", joined.lower())
        self.assertIn("never over-spawn", joined.lower())
        self.assertIn("pipeline without idle waits", joined.lower())
        self.assertIn("worktree cleanup", joined.lower())
        self.assertIn("configured role defaults", joined.lower())
        self.assertIn("sleep <= 15", joined.lower())

    def test_decision_api_user_agent_and_http_error_message(self) -> None:
        import io
        import urllib.error
        from unittest import mock

        cfg = core.load_config(self.cfg_path)
        cfg["decision_model"] = {"provider": "opencode", "model": "jev-1.14", "api_key": "oc_sk_test"}

        captured_headers: dict[str, str] = {}

        class FakeResp:
            def __init__(self, payload: dict) -> None:
                self.body = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *args) -> None:
                return None

        def fake_ok(req, timeout=4.0):
            captured_headers.update({k.lower(): v for k, v in req.header_items()})
            return FakeResp({"answers": {"mode": {"choice": "explore", "confidence": 0.85}}})

        with mock.patch("urllib.request.urlopen", side_effect=fake_ok):
            ok_res = core.decide_project_mode("Inspect roadmap", cfg)
        self.assertFalse(ok_res["fallback"])
        self.assertEqual(ok_res["mode"], "explore")
        self.assertIn("herdr-agent-team", captured_headers.get("user-agent", ""))

        err_body = json.dumps({"error": {"message": "Model access is disabled."}}).encode("utf-8")
        http_err = urllib.error.HTTPError(
            "https://opencode.ai/inference/systemone/v1/systemone",
            403,
            "Forbidden",
            {},
            io.BytesIO(err_body),
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            err_res = core.decide_project_mode("Inspect roadmap", cfg)
        self.assertTrue(err_res["fallback"])
        self.assertIn("HTTP 403: Model access is disabled.", err_res["reason"])

        # Verify `opencode-go` routes jev-1.14 / deepseek-v4.1-flash / qwen3.8-max to `/zen/go/v1/*` with `x-opencode-session`.
        self.assertEqual(
            core._resolve_opencode_target("jev-1.14", "", is_go=True),
            ("systemone", "https://opencode.ai/zen/go/v1/systemone", "jev-1.14"),
        )
        self.assertEqual(
            core._resolve_opencode_target("opencode-go/deepseek-v4.1-flash", ""),
            ("openai_chat", "https://opencode.ai/zen/go/v1/chat/completions", "deepseek-v4.1-flash"),
        )
        self.assertEqual(
            core._resolve_opencode_target("qwen3.8-max", "", is_go=True),
            ("anthropic_messages", "https://opencode.ai/zen/go/v1/messages", "qwen3.8-max"),
        )
        cfg["decision_model"] = {"provider": "opencode-go", "model": "jev-1.14", "api_key": "oc_sk_test"}
        captured_headers.clear()
        with mock.patch("urllib.request.urlopen", side_effect=fake_ok):
            go_res = core.decide_project_mode("Inspect roadmap", cfg)
        self.assertFalse(go_res["fallback"])
        self.assertEqual(go_res["endpoint"], "https://opencode.ai/zen/go/v1/systemone")
        self.assertTrue(captured_headers.get("x-opencode-session", "").startswith("ht-decide-"))

    def test_single_cli_fallback_and_license(self) -> None:
        from unittest import mock

        self.assertTrue((ROOT / "LICENSE").is_file())
        cfg = core.load_config(self.cfg_path)
        # Simulate another person's machine that ONLY has `claude` installed (no `pi`, no `agy`).
        fake_probes = {"agy": None, "pi": None, "claude": "/usr/local/bin/claude", "opencode": None, "codex": None, "freehand": None}
        with (
            mock.patch.object(core, "probe_runtimes", return_value=fake_probes),
            mock.patch.object(core, "find_executable", side_effect=lambda name, *a, **kw: fake_probes.get(name)),
        ):
            rt, model = core.resolve_role_selection("coder", cfg, fallback_missing=True)
            self.assertEqual(rt, "claude")
            self.assertEqual(model, "")
            rt_res, model_res = core.resolve_role_selection("researcher", cfg, fallback_missing=True)
            self.assertEqual(rt_res, "claude")
            self.assertEqual(model_res, "")

    def test_nested_wrap_guarded_env_no_guard_bin_recursion(self) -> None:
        from unittest import mock

        guard_dir = ROOT / "bin" / "guard-bin"
        poisoned_env = {
            "PATH": f"{guard_dir}:{self.stub_bin}:/usr/bin:/bin",
            "HERDR_REAL_GIT": str(guard_dir / "git"),
            "HERDR_REAL_GH": str(guard_dir / "gh"),
            "HERDR_REAL_GLAB": str(guard_dir / "glab"),
        }
        with mock.patch.dict(os.environ, poisoned_env, clear=False):
            cmd = core.wrap_guarded_env("coder", "write", {}, ["git", "status"])
        env_map = dict(item.split("=", 1) for item in cmd[1:] if "=" in item and not item.startswith("-"))
        self.assertNotIn("guard-bin", env_map["HERDR_REAL_GIT"])
        self.assertNotIn("guard-bin", env_map["HERDR_REAL_GH"])
        self.assertNotIn("guard-bin", env_map["HERDR_REAL_GLAB"])
        # Note: PATH starts with guard_dir once and skips duplicate guard-bin entries from parent PATH.
        self.assertEqual(env_map["PATH"].split(":").count(str(guard_dir)), 1)

        # Even if guard-bin/git is called directly with poisoned HERDR_REAL_GIT pointing to itself, it must not loop!
        env = self._env()
        env["HERDR_AGENT_ROLE"] = "coder"
        env["HERDR_REPO_MODE"] = "write"
        env["HERDR_REAL_GIT"] = str(guard_dir / "git")
        env["HERDR_REAL_GH"] = str(guard_dir / "gh")
        env["HERDR_REAL_GLAB"] = str(guard_dir / "glab")
        env["PATH"] = f"{guard_dir}:{self.stub_bin}:/usr/bin:/bin"
        subprocess.run(["git", "--version"], env=env, capture_output=True, text=True, check=True, timeout=3)
        subprocess.run(["gh", "--version"], env=env, capture_output=True, text=True, check=True, timeout=3)
        subprocess.run(["glab", "--version"], env=env, capture_output=True, text=True, check=True, timeout=3)
        calls = self.call_log.read_text(encoding="utf-8")
        self.assertIn("git --version", calls)
        self.assertIn("gh --version", calls)
        self.assertIn("glab --version", calls)

    def test_ht_timeout_and_recursion_depth_guard(self) -> None:
        ht_timeout = ROOT / "bin" / "ht-timeout"
        guard_dir = ROOT / "bin" / "guard-bin"

        # 1. Normal fast command passes exit code through.
        ok = subprocess.run([str(ht_timeout), "5", "python3", "-c", "import sys; sys.exit(0)"], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)

        # 2. Hanging command times out and returns 124 cleanly.
        hang = subprocess.run(
            [str(ht_timeout), "0.3", "python3", "-c", "import time; time.sleep(5)"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(hang.returncode, 124)
        self.assertIn("timed out", hang.stderr)

        # 3. Recursion depth limit fails fast with exit 126.
        env = self._env()
        env["HERDR_AGENT_ROLE"] = "coder"
        env["HERDR_REPO_MODE"] = "write"
        env["HERDR_GUARD_DEPTH"] = "3"
        env["PATH"] = f"{guard_dir}:{self.stub_bin}:/usr/bin:/bin"
        deep = subprocess.run(["git", "--version"], env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(deep.returncode, 126)
        self.assertIn("recursion depth limit", deep.stderr)

        # 4. guard-bin/git enforces HERDR_GUARD_TIMEOUT using ht-timeout.
        hang_bin = self.tmp_path / "hang_bin"
        hang_bin.mkdir(parents=True, exist_ok=True)
        hang_git = hang_bin / "git"
        hang_git.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n", encoding="utf-8")
        hang_git.chmod(0o755)
        env2 = self._env()
        env2["HERDR_AGENT_ROLE"] = "coder"
        env2["HERDR_REPO_MODE"] = "write"
        env2["HERDR_REAL_GIT"] = str(hang_git)
        env2["HERDR_GUARD_TIMEOUT"] = "0.4"
        env2["HERDR_GUARD_DEPTH"] = "0"
        env2["PATH"] = f"{guard_dir}:/usr/bin:/bin"
        timed = subprocess.run([str(guard_dir / "git"), "status"], env=env2, capture_output=True, text=True, timeout=5)
        self.assertEqual(timed.returncode, 124)

    def test_run_json_cmd_timeout_raises_runtime_error(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            core.run_json_cmd([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.2)
        self.assertIn("timed out", str(ctx.exception))

    def test_swarm_worktree_instance_and_safe_cleanup(self) -> None:
        import shutil
        from unittest import mock

        real_git = shutil.which("git") or "/usr/bin/git"
        env = self._env()
        env["HERDR_REAL_GIT"] = real_git

        brief = self.tmp_path / "swarm_brief.md"
        brief.write_text("Implement auth module", encoding="utf-8")

        # 1. hteam-spawn --instance & --worktree --dry-run produces isolated label/worktree preview without creating it.
        dry = subprocess.run(
            [
                str(BIN / "hteam-spawn"),
                "coder",
                str(brief),
                "--project",
                "demo_app",
                "--cwd",
                str(self.project_dir),
                "--controller",
                "t10",
                "--mode",
                "implement",
                "--instance",
                "auth",
                "--work-branch",
                "feat/auth",
                "--worktree",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        dry_data = json.loads(dry.stdout)
        self.assertEqual(dry_data["label"], "coder-demo_app-auth")
        self.assertEqual(dry_data["instance"], "auth")
        self.assertTrue(dry_data["worktree"])
        self.assertIn("feat-auth", dry_data["cwd"])
        self.assertFalse(Path(dry_data["cwd"]).exists())

        # 2. Real git repo with two isolated Swarm worktrees + safe cleanup checks.
        repo = self.tmp_path / "swarm_repo"
        repo.mkdir(parents=True)
        subprocess.run([real_git, "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run([real_git, "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        subprocess.run([real_git, "-C", str(repo), "config", "user.name", "Tester"], check=True)
        (repo / "README.md").write_text("base\n", encoding="utf-8")
        subprocess.run([real_git, "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run([real_git, "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

        with mock.patch.dict(os.environ, {"HT_CONFIG": env["HT_CONFIG"], "HT_STATE_DIR": env["HT_STATE_DIR"], "HERDR_REAL_GIT": real_git}, clear=False):
            wt_auth, base_ref = core.create_swarm_worktree(str(repo), "feat/auth", "demo_app", "auth")
            wt_ui, _ = core.create_swarm_worktree(str(repo), "feat/ui", "demo_app", "ui")
            self.assertEqual(base_ref, "main")
            self.assertNotEqual(wt_auth, wt_ui)
            self.assertTrue(Path(wt_auth).is_dir())
            self.assertTrue(Path(wt_ui).is_dir())

            # List via `ht worktree list --json`
            listed = subprocess.run([str(BIN / "ht"), "worktree", "list", "--json"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(len(json.loads(listed.stdout)["worktrees"]), 2)

            # Dirty worktree must NOT be deleted on safe cleanup.
            (Path(wt_auth) / "auth.txt").write_text("wip\n", encoding="utf-8")
            dirty_clean = subprocess.run([str(BIN / "ht"), "worktree", "cleanup", wt_auth], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(dirty_clean.stdout)["worktrees"][0]["status"], "skipped_dirty")
            self.assertTrue(Path(wt_auth).is_dir())

            # Committed but unmerged worktree must NOT be deleted on safe cleanup.
            subprocess.run([real_git, "-C", wt_auth, "add", "auth.txt"], check=True)
            subprocess.run([real_git, "-C", wt_auth, "commit", "-m", "add auth"], check=True, capture_output=True)
            unmerged_clean = subprocess.run([str(BIN / "ht"), "worktree", "cleanup", wt_auth], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(unmerged_clean.stdout)["worktrees"][0]["status"], "skipped_unmerged")
            self.assertTrue(Path(wt_auth).is_dir())

            # Once merged into main, safe cleanup removes both clean worktrees cleanly.
            subprocess.run([real_git, "-C", str(repo), "merge", "--no-ff", "feat/auth", "-m", "merge auth"], check=True, capture_output=True)
            final_clean = subprocess.run([str(BIN / "ht"), "worktree", "cleanup"], env=env, capture_output=True, text=True, check=True)
            statuses = {item["branch"]: item["status"] for item in json.loads(final_clean.stdout)["worktrees"]}
            self.assertEqual(statuses["feat/auth"], "removed")
            self.assertEqual(statuses["feat/ui"], "removed")
            self.assertFalse(Path(wt_auth).exists())
            self.assertFalse(Path(wt_ui).exists())
            self.assertEqual(core.load_tracked_worktrees(), {})

    def test_okf_vault_lint_archive_recall_and_proactive_digest(self) -> None:
        env = self._env()
        vault_dir = self.tmp_path / "vault"
        core.init_vault(str(vault_dir))
        proj_notes = vault_dir / "projects" / "demo_app"
        proj_notes.mkdir(parents=True)
        (proj_notes / "index.md").write_text("# Demo App Index\nOverview\n", encoding="utf-8")
        (proj_notes / "plan.md").write_text(
            "---\ntype: project-note\nproject: demo_app\ndate: 2026-12-08\nstatus: draft\n---\n\n# Plan\n- [ ] Finish payment callback\n",
            encoding="utf-8",
        )
        # Missing frontmatter file should fail `ht vault lint`
        (proj_notes / "broken.md").write_text("# No frontmatter\n", encoding="utf-8")

        # Out-of-order + duplicate dates + old entries in log.md
        (vault_dir / "log.md").write_text(
            "# Update Log\n\n"
            "## 2026-12-08\n"
            "### [demo_app](projects/demo_app)\n"
            "- **Task:** Payment setup\n"
            "- **Verdict:** draft only; awaiting confirmation.\n\n"
            "## 2026-08-10\n"
            "- Older aug item 1\n\n"
            "## 2026-10-05\n"
            "- Oct item out of order\n\n"
            "## 2026-08-10\n"
            "- Older aug item 2\n",
            encoding="utf-8",
        )

        # 1. Lint detects broken concept note + out-of-order log.md
        lint_bad = subprocess.run(
            [str(BIN / "ht"), "vault", "lint", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(lint_bad.returncode, 1)
        lint_data = json.loads(lint_bad.stdout)
        self.assertFalse(lint_data["ok"])
        self.assertTrue(any("broken.md" in e for e in lint_data["errors"]))
        self.assertTrue(any("newest-first" in e for e in lint_data["errors"]))

        # Fix broken note and run `ht vault archive --apply`
        (proj_notes / "broken.md").unlink()
        arch_dry = subprocess.run(
            [str(BIN / "ht"), "vault", "archive", "--vault-path", str(vault_dir), "--keep-days", "30"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(json.loads(arch_dry.stdout)["dry_run"])
        self.assertFalse((vault_dir / "logs" / "archive" / "2026-08.md").exists())

        arch_apply = subprocess.run(
            [str(BIN / "ht"), "vault", "archive", "--vault-path", str(vault_dir), "--keep-days", "30", "--apply"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        arch_res = json.loads(arch_apply.stdout)
        self.assertEqual(arch_res["kept_dates"], 1)
        self.assertEqual(arch_res["archived_dates"], 2)
        aug_arch = (vault_dir / "logs" / "archive" / "2026-08.md").read_text(encoding="utf-8")
        self.assertIn("type: activity-log-archive", aug_arch)
        self.assertIn("Older aug item 1", aug_arch)
        self.assertIn("Older aug item 2", aug_arch)

        # Now `ht vault lint` passes cleanly!
        lint_ok = subprocess.run(
            [str(BIN / "ht"), "vault", "lint", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(json.loads(lint_ok.stdout)["ok"])

        # 2. `ht vault recall` & `hteam-open-project` auto-recall + `--initial-task`
        recall = subprocess.run(
            [str(BIN / "ht"), "vault", "recall", "demo_app", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        rec_data = json.loads(recall.stdout)
        self.assertEqual(rec_data["index_file"], "projects/demo_app/index.md")
        self.assertTrue(rec_data["open_items"])
        self.assertTrue(rec_data["recent_logs"])

        pm_open = subprocess.run(
            [
                str(BIN / "hteam-open-project"),
                "demo_app",
                "--controller",
                "t10",
                "--mode",
                "fix",
                "--vault-path",
                str(vault_dir),
                "--initial-task",
                "Finish payment callback",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        pm_joined = " ".join(json.loads(pm_open.stdout)["argv"])
        self.assertIn("Auto-recalled Project Memory", pm_joined)
        self.assertIn("Finish payment callback", pm_joined)

        # 3. `ht digest` and `ht --dry-run` include Proactive Startup Digest for pending tasks
        dig = subprocess.run(
            [str(BIN / "ht"), "digest", "--vault-path", str(vault_dir), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        dig_data = json.loads(dig.stdout)
        self.assertTrue(any(it["project"] == "demo_app" for it in dig_data["pending_items"]))

        start_dry = subprocess.run(
            [str(BIN / "ht"), "--vault-path", str(vault_dir), "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        orch_joined = " ".join(json.loads(start_dry.stdout)["argv"])
        self.assertIn("Proactive Startup Digest", orch_joined)
        self.assertIn("demo_app", orch_joined)

        # PM brief explicitly instructs automatic Vault recording without asking permission or waiting for merge/deploy
        pm_dry = subprocess.run(
            [str(BIN / "hteam-open-project"), "demo_app", "--controller", "t10", "--mode", "fix", "--vault-path", str(vault_dir), "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        pm_joined = " ".join(json.loads(pm_dry.stdout)["argv"])
        self.assertIn("spawn `documenter` automatically without asking the Human first", pm_joined)
        self.assertIn("do NOT wait for merge/deploy", pm_joined)

    def test_guard_bin_sleep_blocks_pm_polling_but_allows_subsecond_and_workers(self) -> None:
        guard_dir = ROOT / "bin" / "guard-bin"
        env_pm = self._env()
        env_pm["HERDR_AGENT_ROLE"] = "pm"
        env_pm["HERDR_REPO_MODE"] = "read_only"
        env_pm["HERDR_REAL_SLEEP"] = "/bin/sleep"
        env_pm["PATH"] = f"{guard_dir}:/bin:/usr/bin"

        # Default max is 15s: sleeping > 15s (e.g. 20s or 1m) is blocked with exit 126
        blk = subprocess.run(["sleep", "20"], env=env_pm, capture_output=True, text=True, timeout=3)
        self.assertEqual(blk.returncode, 126)
        self.assertIn("max 15s startup check only", blk.stderr)

        blk_min = subprocess.run(["sleep", "1m"], env=env_pm, capture_output=True, text=True, timeout=3)
        self.assertEqual(blk_min.returncode, 126)

        # Short startup check within configured limit (HERDR_GUARD_MAX_SLEEP) is allowed
        env_pm_short = dict(env_pm)
        env_pm_short["HERDR_GUARD_MAX_SLEEP"] = "0.2"
        blk_over = subprocess.run(["sleep", "0.5"], env=env_pm_short, capture_output=True, text=True, timeout=3)
        self.assertEqual(blk_over.returncode, 126)
        sub = subprocess.run(["sleep", "0.05"], env=env_pm_short, capture_output=True, text=True, timeout=3)
        self.assertEqual(sub.returncode, 0)

        # Worker role (`coder`) is allowed to run `sleep` freely
        env_coder = dict(env_pm)
        env_coder["HERDR_AGENT_ROLE"] = "coder"
        env_coder["HERDR_REPO_MODE"] = "write"
        ok = subprocess.run(["sleep", "0.05"], env=env_coder, capture_output=True, text=True, timeout=3)
        self.assertEqual(ok.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
