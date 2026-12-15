#!/usr/bin/env python3
"""Core runtime resolver, model-lock validator, and Herdr bridge for ht."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
PROTECTED_BRANCHES = {"main", "master", "dev", "uat", "prod", "staging", "production", "release"}


def default_config_path() -> Path:
    """Resolve config.json location, honoring HT_CONFIG and HERDR_PLUGIN_CONFIG_DIR."""
    explicit = (os.environ.get("HT_CONFIG") or os.environ.get("HTEAM_LITE_CONFIG") or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    plugin_dir = os.environ.get("HERDR_PLUGIN_CONFIG_DIR", "").strip()
    if plugin_dir:
        return Path(os.path.expanduser(plugin_dir)) / "config.json"
    primary = Path(os.path.expanduser("~/.config/herdr-agent-team/config.json"))
    plugin_cfg = Path(os.path.expanduser("~/.config/herdr/plugins/config/herdr.agent-team/config.json"))
    legacy = Path(os.path.expanduser("~/.config/herdr-app-team-lite/config.json"))
    if primary.is_file():
        return primary
    if plugin_cfg.is_file():
        return plugin_cfg
    if legacy.is_file():
        return legacy
    return primary


def default_state_dir() -> Path:
    """Resolve runtime state dir, honoring HT_STATE_DIR and HERDR_PLUGIN_STATE_DIR."""
    explicit = (os.environ.get("HT_STATE_DIR") or os.environ.get("HTEAM_LITE_STATE_DIR") or "").strip()
    if explicit:
        return Path(os.path.expanduser(explicit))
    plugin_state = os.environ.get("HERDR_PLUGIN_STATE_DIR", "").strip()
    if plugin_state:
        return Path(os.path.expanduser(plugin_state))
    return Path(os.path.expanduser("~/.local/state/herdr-agent-team"))


_INITIAL_CONFIG_PATH = default_config_path()
DEFAULT_CONFIG_PATH = _INITIAL_CONFIG_PATH
_INITIAL_REGISTRY_PATH = Path(
    os.environ.get(
        "HERDR_WORKSPACE_REGISTRY",
        os.path.expanduser("~/Workspaces/.agents/workspace-registry.yaml"),
    )
)
DEFAULT_REGISTRY_PATH = _INITIAL_REGISTRY_PATH
_INITIAL_STATE_DIR = default_state_dir()
DEFAULT_STATE_DIR = _INITIAL_STATE_DIR

SUPPORTED_RUNTIMES = ("agy", "pi", "claude", "opencode", "codex", "freehand")
WORKFLOW_MODES = ("explore", "quick", "fix", "implement")
PROJECT_MODES = ("auto", "explore", "quick", "fix", "implement")
MODE_ALIASES = {
    "fast": "quick",
    "direct": "quick",
    "small-change": "quick",
    "quick-edit": "quick",
    "reviewed": "fix",
    "review": "fix",
    "fix-bug": "fix",
    "full": "implement",
    "new-feature": "implement",
}
MODE_CRITERIA: dict[str, str] = {
    "explore": "Read-only inspection, code explanation, root-cause check, or checking git/PR/MR/UAT merge status; NO file edits.",
    "quick": "Direct small tweak (e.g. changing colors, copy, config, or a clear minor edit) done by coder directly WITHOUT reviewer or tester.",
    "fix": "Bugfix or targeted code change that needs an independent reviewer check on the diff, WITHOUT running a full feature/test loop.",
    "implement": "New feature, multi-file architecture change, or high-risk work requiring full loop: SA spec, coder, reviewer, and tester.",
}
DECISION_PROVIDERS: dict[str, dict[str, Any]] = {
    "opencode-go": {
        "label": "OpenCode Go Subscription (opencode.ai/zen/go)",
        "endpoint": "https://opencode.ai/zen/go/v1/systemone",
        "models_url": "https://opencode.ai/zen/go/v1/models",
        "default_model": "jev-1.14",
        "env_vars": ["OPENCODE_API_KEY"],
        "models": [
            "jev-1.14",
            "gemini-decision-1",
            "gpt-6-luna-decision",
            "deepseek-v4.1-flash",
            "glm-5.3-flash",
            "claude-haiku-5-5",
        ],
    },
    "opencode": {
        "label": "OpenCode Console (opencode.ai/inference/systemone)",
        "endpoint": "https://opencode.ai/inference/systemone/v1/systemone",
        "models_url": "https://opencode.ai/zen/v1/models",
        "default_model": "jev-1.13-free",
        "env_vars": ["OPENCODE_API_KEY"],
        "models": [
            "jev-1.13-free",
            "jev-1.14",
            "gemini-decision-1",
            "gpt-6-luna-decision",
        ],
    },
    "openai": {
        "label": "OpenAI Decisions API",
        "endpoint": "https://api.openai.com/v1/decisions",
        "default_model": "gpt-6-luna",
        "env_vars": ["OPENAI_API_KEY"],
        "models": ["gpt-6-luna", "gpt-6-luna-decision"],
    },
    "gemini": {
        "label": "Google Gemini Decisions API",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/decisions:create",
        "default_model": "gemini-decision-1",
        "env_vars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "models": ["gemini-decision-1"],
    },
    "jev": {
        "label": "TypeSafe Jev (System One)",
        "endpoint": "https://api.typesafe.ai/v1/systemone",
        "default_model": "jev-1.14.0",
        "env_vars": ["TYPESAFE_API_KEY", "JEV_API_KEY"],
        "models": ["jev-1.14.0", "jev-latest"],
    },
    "subq": {
        "label": "SubQ Decision API (subq.ai)",
        "endpoint": "https://api.subq.ai/v1/systemone",
        "default_model": "subq-snap-1.3",
        "env_vars": ["SUBQ_API_KEY"],
        "models": ["subq-snap-1.3", "subq-snap-latest", "subq-savant-1.4"],
    },
}
READ_ONLY_ROLES = {
    "orchestrator",
    "pm",
    "supervisor",
    "reviewer",
    "tester",
    "sa",
    "researcher",
    "investigator",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "space_name": "Herdr Team",
    "transport": "auto",
    "workspace_root": "~/Workspaces",
    "registry_path": "",
    "default_workflow_mode": "fix",
    "vault_path": "",
    "activity_log": "",
    "decision_model": {
        "provider": "none",
        "model": "",
        "endpoint": "",
        "api_key_env": "",
        "api_key": "",
        "confidence_threshold": 0.65,
        "fallback_mode": "fix",
    },
    "blocked_providers": [],
    "blocked_models": [],
    "roles": {
        "orchestrator": {"runtime": "ask", "model": "", "locked": False},
        "pm": {"runtime": "ask", "model": "", "locked": False},
        "coder": {"runtime": "pi", "model": "", "locked": False},
        "reviewer": {"runtime": "claude", "model": "", "locked": False},
        "tester": {"runtime": "pi", "model": "", "locked": False},
        "refactor": {"runtime": "pi", "model": "kiro/claude-haiku-5-5", "locked": False},
        "researcher": {"runtime": "agy", "model": "gemini-4-hydrogen-medium", "locked": False},
        "investigator": {"runtime": "claude", "model": "sonnet", "locked": False},
        "documenter": {"runtime": "pi", "model": "opencode-go/deepseek-v4.1-flash", "locked": False},
        "sa": {"runtime": "claude", "model": "opus", "locked": False},
    },
}


def find_executable(name: str, env_override: str | None = None) -> str | None:
    """Resolve an executable from env override, PATH, or standard user install paths."""
    if env_override:
        override_val = os.environ.get(env_override, "").strip()
        if override_val:
            return override_val
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")):
        candidate = os.path.join(prefix, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def probe_runtimes() -> dict[str, str | None]:
    """Return {runtime: path_or_none} for all supported agent CLIs."""
    return {rt: find_executable(rt) for rt in SUPPORTED_RUNTIMES}


def normalize_workflow_mode(mode: str, default: str = "fix", allow_auto: bool = False) -> str:
    """Normalize workflow mode name, mapping legacy aliases (fast->fix, full->implement)."""
    raw = (mode or "").strip().lower()
    if not raw:
        raw = default
    raw = MODE_ALIASES.get(raw, raw)
    allowed = PROJECT_MODES if allow_auto else WORKFLOW_MODES
    if raw not in allowed:
        raise ValueError(f"Unsupported mode '{mode}'. Choose from: {', '.join(allowed)}")
    return raw


def resolve_config_path(path: Path | None = None) -> Path:
    """Resolve active config file path dynamically while preserving DEFAULT_CONFIG_PATH overrides."""
    if path is not None:
        return path
    if DEFAULT_CONFIG_PATH != _INITIAL_CONFIG_PATH:
        return DEFAULT_CONFIG_PATH
    return default_config_path()


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load config JSON merged with defaults."""
    resolved = resolve_config_path(path)
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if resolved.is_file():
        user_cfg = json.loads(resolved.read_text(encoding="utf-8"))
        for key in (
            "space_name",
            "transport",
            "workspace_root",
            "registry_path",
            "default_workflow_mode",
            "vault_path",
            "activity_log",
            "blocked_providers",
            "blocked_models",
        ):
            if key in user_cfg:
                cfg[key] = user_cfg[key]
        cfg["default_workflow_mode"] = normalize_workflow_mode(
            str(cfg.get("default_workflow_mode") or "fix"), allow_auto=True
        )
        if isinstance(user_cfg.get("decision_model"), dict):
            cfg["decision_model"].update(user_cfg["decision_model"])
            fb = str(cfg["decision_model"].get("fallback_mode") or "fix")
            cfg["decision_model"]["fallback_mode"] = normalize_workflow_mode(fb, allow_auto=False)
        for role, role_cfg in (user_cfg.get("roles") or {}).items():
            base = cfg["roles"].setdefault(role, {"runtime": "ask", "model": "", "locked": False})
            base.update(role_cfg or {})
    return cfg


def save_config(cfg: dict[str, Any], path: Path | None = None) -> None:
    """Persist config atomically, restricting permissions if an inline API key is saved."""
    resolved = resolve_config_path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp = resolved.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if (cfg.get("decision_model") or {}).get("api_key"):
        os.chmod(tmp, 0o600)
    os.replace(tmp, resolved)


def is_model_blocked(model: str, cfg: dict[str, Any]) -> str | None:
    """Return block reason if model or provider is blocked, else None."""
    if not model:
        return None
    provider = model.split("/", 1)[0].strip() if "/" in model else ""
    blocked_providers = [p.strip() for p in (cfg.get("blocked_providers") or []) if p]
    if provider and provider in blocked_providers:
        return f"blocked provider '{provider}'"
    for pattern in cfg.get("blocked_models") or []:
        pat = str(pattern).strip()
        if pat and fnmatch.fnmatch(model, pat):
            return f"blocked by '{pat}'"
    return None


def validate_model_allowed(model: str, cfg: dict[str, Any]) -> None:
    """Raise ValueError if model or its provider is locked/blocked in config."""
    reason = is_model_blocked(model, cfg)
    if reason:
        raise ValueError(f"Model '{model}' is locked/blocked ({reason})")


def _read_json_safe(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _models_from_team_json(runtime: str) -> list[str]:
    candidates = [
        Path(os.path.expanduser("~/.agents/team.json")),
        ROOT_DIR.parent / "skills" / "herdr-agent-team" / "config" / "team.json",
    ]
    found: list[str] = []
    for path in candidates:
        data = _read_json_safe(path)
        for role_cfg in (data.get("roles") or {}).values():
            if not isinstance(role_cfg, dict):
                continue
            for m in (role_cfg.get("models") or {}).get(runtime) or []:
                if isinstance(m, str) and m and m not in found:
                    found.append(m)
        if found:
            break
    return found


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _parse_agy_models_output(raw: str) -> list[str]:
    """Parse stdout from `agy models` (JSON or text lines/table)."""
    cleaned = _strip_ansi(raw).strip()
    if not cleaned:
        return []
    if cleaned.startswith("[") or cleaned.startswith("{"):
        try:
            data = json.loads(cleaned)
            items = data if isinstance(data, list) else (data.get("models") or data.get("data") or [])
            out: list[str] = []
            for item in items:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
                elif isinstance(item, dict):
                    val = item.get("id") or item.get("name") or item.get("model")
                    if isinstance(val, str) and val.strip():
                        out.append(val.strip())
            if out:
                return out
        except Exception:
            pass

    out = []
    for line in cleaned.splitlines():
        s = re.sub(r"^[\s>*•\-]+", "", line).strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith(("available ", "models", "model ", "id ", "name ", "usage:", "error:", "---", "===")):
            continue
        if set(s) <= set("-=_|+ "):
            continue
        # If formatted as columns (`id   Display Name   ...`), take the first column ID
        col = re.split(r"\s{2,}|\t", s, maxsplit=1)[0].strip()
        if col and col not in out:
            out.append(col)
    return out


def _pi_connected_models_and_providers() -> tuple[list[str], set[str]]:
    """Return (available_models, connected_providers) from live `pi --list-models` and ~/.pi/agent."""
    live_models: list[str] = []
    connected_providers: set[str] = set()

    pi_bin = find_executable("pi")
    if pi_bin:
        try:
            env = os.environ.copy()
            env["NO_COLOR"] = "1"
            node_dir = str(Path(pi_bin).resolve().parent)
            if node_dir not in env.get("PATH", ""):
                env["PATH"] = f"{node_dir}:/opt/homebrew/bin:/usr/local/bin:{env.get('PATH', '')}"
            proc = subprocess.run([pi_bin, "--list-models"], capture_output=True, text=True, timeout=6, env=env)
            if proc.returncode == 0:
                for line in _strip_ansi(proc.stdout).splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and "/" not in parts[0] and parts[0].lower() not in ("provider", "no") and not parts[0].startswith("-"):
                        prov, mid = parts[0].strip(), parts[1].strip()
                        connected_providers.add(prov)
                        full = f"{prov}/{mid}"
                        if full not in live_models:
                            live_models.append(full)
        except Exception:
            pass

    auth_data = _read_json_safe(Path(os.path.expanduser("~/.pi/agent/auth.json")))
    for k in auth_data.keys():
        if isinstance(k, str) and k.strip():
            connected_providers.add(k.strip())

    models_cfg = _read_json_safe(Path(os.path.expanduser("~/.pi/agent/models.json")))
    for k in (models_cfg.get("providers") or {}).keys():
        if isinstance(k, str) and k.strip():
            connected_providers.add(k.strip())

    return live_models, connected_providers


def discover_models(runtime: str, cfg: dict[str, Any] | None = None) -> list[str]:
    """Discover available models for a runtime from local CLI configs/commands and team.json."""
    models: list[str] = []

    def add(item: str) -> None:
        val = item.strip()
        if val and val not in models:
            models.append(val)

    if cfg:
        for m in ((cfg.get("models_catalog") or {}).get(runtime) or []):
            add(str(m))

    if runtime == "pi":
        live_models, connected_providers = _pi_connected_models_and_providers()
        pi_settings = _read_json_safe(Path(os.path.expanduser("~/.pi/agent/settings.json")))
        enabled = [str(m).strip() for m in (pi_settings.get("enabledModels") or []) if str(m).strip()]
        if enabled:
            for m in enabled:
                prov = m.split("/", 1)[0] if "/" in m else ""
                if not connected_providers or (prov and prov in connected_providers):
                    add(m)
        for m in live_models:
            add(m)
    elif runtime == "claude":
        claude_settings = _read_json_safe(Path(os.path.expanduser("~/.claude/settings.json")))
        if claude_settings.get("model"):
            add(str(claude_settings["model"]))
        for alias in ("sonnet", "opus", "haiku"):
            add(alias)
    elif runtime == "opencode":
        oc_bin = find_executable("opencode")
        if oc_bin:
            try:
                proc = subprocess.run([oc_bin, "models"], capture_output=True, text=True, timeout=4)
                for line in proc.stdout.splitlines():
                    tok = line.strip().split()[0] if line.strip() else ""
                    if "/" in tok:
                        add(tok)
            except Exception:
                pass
    elif runtime == "codex":
        codex_toml = Path(os.path.expanduser("~/.codex/config.toml"))
        try:
            if codex_toml.is_file():
                for line in codex_toml.read_text(encoding="utf-8").splitlines():
                    m = re.match(r'^\s*model\s*=\s*"([^"]+)"', line)
                    if m:
                        add(m.group(1))
        except Exception:
            pass
        cache = _read_json_safe(Path(os.path.expanduser("~/.codex/models_cache.json")))
        for item in cache.get("models") or []:
            if isinstance(item, dict) and item.get("slug"):
                add(str(item["slug"]))
    elif runtime == "freehand":
        fh_bin = find_executable("freehand")
        if fh_bin:
            try:
                proc = subprocess.run([fh_bin, "models"], capture_output=True, text=True, timeout=6)
                for line in proc.stdout.splitlines():
                    tok = line.strip().split()[0] if line.strip() else ""
                    if tok and not tok.startswith("-"):
                        add(tok)
            except Exception:
                pass
    elif runtime == "agy":
        agy_bin = find_executable("agy")
        if agy_bin:
            try:
                env = os.environ.copy()
                env["NO_COLOR"] = "1"
                proc = subprocess.run([agy_bin, "models"], capture_output=True, text=True, timeout=5, env=env)
                if proc.returncode == 0:
                    for m in _parse_agy_models_output(proc.stdout):
                        add(m)
            except Exception:
                pass
        if not models:
            for known in ("gemini-3.8-flash-medium", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-high"):
                add(known)

    if runtime not in ("agy", "pi") or not models:
        for m in _models_from_team_json(runtime):
            add(m)
    return models


def resolve_role_selection(
    role: str,
    cfg: dict[str, Any],
    requested_runtime: str = "",
    requested_model: str = "",
    fallback_missing: bool = False,
) -> tuple[str, str]:
    """Resolve runtime and model for a role, enforcing role locks and blocked models."""
    role_cfg = (cfg.get("roles") or {}).get(role) or {}
    locked = bool(role_cfg.get("locked", False))
    cfg_rt = str(role_cfg.get("runtime") or "ask").strip()
    cfg_model = str(role_cfg.get("model") or "").strip()

    if locked:
        if requested_runtime and requested_runtime != cfg_rt and cfg_rt != "ask":
            raise ValueError(
                f"Role '{role}' is locked to runtime '{cfg_rt}' (got '{requested_runtime}')"
            )
        if requested_model and cfg_model and requested_model != cfg_model:
            raise ValueError(
                f"Role '{role}' is locked to model '{cfg_model}' (got '{requested_model}')"
            )
        runtime = cfg_rt
        model = cfg_model
    else:
        runtime = requested_runtime.strip() or cfg_rt
        model = requested_model.strip() or cfg_model

    if runtime in ("", "ask", "auto"):
        available = [rt for rt, p in probe_runtimes().items() if p]
        if not available:
            raise ValueError(f"No supported agent CLI found ({', '.join(SUPPORTED_RUNTIMES)})")
        runtime = available[0]
    elif fallback_missing and not locked and not requested_runtime.strip() and not find_executable(runtime):
        available = [rt for rt, p in probe_runtimes().items() if p]
        if available:
            runtime = available[0]
            if not requested_model.strip():
                model = ""

    if runtime not in SUPPORTED_RUNTIMES:
        raise ValueError(
            f"Unsupported runtime '{runtime}'. Supported: {', '.join(SUPPORTED_RUNTIMES)}"
        )

    validate_model_allowed(model, cfg)
    return runtime, model


def strip_frontmatter(text: str) -> str:
    """Remove leading YAML frontmatter block if present."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5 :].lstrip("\n")
    return text


def load_role_prompt(role: str) -> str:
    """Load role instructions from local roles/ directory, with canonical skill fallback."""
    role_path = ROOT_DIR / "roles" / f"{role}.md"
    if role_path.is_file():
        return strip_frontmatter(role_path.read_text(encoding="utf-8")).strip()
    canonical = ROOT_DIR.parent / "skills" / "herdr-agent-team" / "references" / "roles" / f"{role}.md"
    if canonical.is_file():
        return strip_frontmatter(canonical.read_text(encoding="utf-8")).strip()
    return f"# Role: {role}\nFollow controller instructions carefully."


def build_agent_argv(
    role: str,
    runtime: str,
    model: str,
    label: str,
    cwd: str,
    role_prompt: str,
    initial_prompt: str = "",
) -> tuple[list[str], dict[str, str]]:
    """Build (argv, extra_env) to start the chosen runtime cleanly inside a Herdr terminal."""
    cli = find_executable(runtime) or runtime
    read_only = role in READ_ONLY_ROLES
    combined = role_prompt if not initial_prompt else f"{role_prompt}\n\n{initial_prompt}"
    extra_env: dict[str, str] = {}

    if runtime == "agy":
        argv = [cli, "--dangerously-skip-permissions"]
        if model:
            argv += ["--model", model]
        argv += ["-i", combined]
    elif runtime == "pi":
        argv = [cli, "--name", label]
        if read_only:
            argv += ["--system-prompt", role_prompt, "--exclude-tools", "edit,write"]
        else:
            argv += ["--append-system-prompt", role_prompt]
        if model:
            argv += ["--model", model]
        if initial_prompt:
            argv.append(initial_prompt)
    elif runtime == "claude":
        argv = [cli, "--dangerously-skip-permissions", "--name", label]
        if read_only:
            argv += ["--disallowedTools", "Edit,Write,NotebookEdit", "--system-prompt", role_prompt]
        else:
            argv += ["--append-system-prompt", role_prompt]
        if model:
            argv += ["--model", model]
        if initial_prompt:
            argv.append(initial_prompt)
    elif runtime == "opencode":
        if model:
            extra_env["OPENCODE_CONFIG_CONTENT"] = json.dumps({"model": model})
        argv = [cli, "--auto", "--prompt", combined]
    elif runtime == "codex":
        argv = [cli, "--full-auto"]
        if model:
            argv += ["-m", model]
        argv.append(combined)
    elif runtime == "freehand":
        go_model = model.split("/", 1)[1] if "/" in model else model
        if role in ("orchestrator", "pm"):
            launcher = find_executable("freehand-resident") or str(ROOT_DIR / "bin" / "freehand-resident")
            argv = [launcher, "--first", combined, "--label", label]
            if go_model:
                argv += ["--model", go_model]
        else:
            launcher = find_executable("freehand-go") or str(ROOT_DIR / "bin" / "freehand-go")
            if go_model:
                extra_env["FREEHAND_GO_MODEL"] = go_model
            extra_env["FREEHAND_GO_SESSION"] = "fh-" + re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
            argv = [launcher, "-p", combined]
    else:
        raise ValueError(f"Unsupported runtime: {runtime}")

    return argv, extra_env


def parse_workspace_registry(registry_path: Path = DEFAULT_REGISTRY_PATH) -> list[dict[str, str]]:
    """Parse workspace-registry.yaml using PyYAML if available, else stdlib fallback."""
    if not registry_path.is_file():
        return []
    raw = registry_path.read_text(encoding="utf-8")

    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw) or {}
        projects: list[dict[str, str]] = []
        for key, entry in (data.get("projects") or {}).items():
            entry = entry or {}
            name = str(entry.get("name") or key)
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            projects.append(
                {
                    "key": str(key),
                    "name": name,
                    "slug": slug,
                    "path": os.path.expanduser(str(entry.get("path") or "")),
                    "status": str(entry.get("status") or "active"),
                    "description": str(entry.get("description") or "").strip(),
                }
            )
        return projects
    except ImportError:
        return _parse_registry_fallback(raw)


def _parse_registry_fallback(raw: str) -> list[dict[str, str]]:
    """Minimal stdlib YAML parser for workspace-registry.yaml when PyYAML is absent."""
    projects: list[dict[str, str]] = []
    in_projects = False
    current: dict[str, str] | None = None

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            in_projects = stripped.startswith("projects:")
            continue
        if not in_projects:
            continue

        if re.match(r"^-\s*name\s*:", stripped) or (indent == 2 and stripped.endswith(":")):
            if current:
                projects.append(current)
            if stripped.startswith("-"):
                val = stripped.split(":", 1)[1].strip().strip("\"'")
                current = {"key": val, "name": val, "slug": "", "path": "", "status": "active", "description": ""}
            else:
                key = stripped[:-1].strip()
                current = {"key": key, "name": key, "slug": "", "path": "", "status": "active", "description": ""}
            continue

        if current and indent == 4 and ":" in stripped:
            k, v = stripped.split(":", 1)
            k = k.strip()
            v = v.strip().strip("\"'")
            if k in ("name", "path", "status", "description"):
                current[k] = os.path.expanduser(v) if k == "path" else v

    if current:
        projects.append(current)

    for p in projects:
        p["slug"] = re.sub(r"[^a-z0-9]+", "_", p["name"].lower()).strip("_")
    return projects


def slugify_project_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def resolve_workspace_root(cfg: dict[str, Any], override: str = "") -> str:
    """Resolve workspaces root folder from override, HERDR_WORKSPACE_ROOT, or config."""
    raw = (
        override
        or os.environ.get("HERDR_WORKSPACE_ROOT", "")
        or str(cfg.get("workspace_root") or "~/Workspaces")
    ).strip()
    return os.path.abspath(os.path.expanduser(raw))


def resolve_registry_path(
    cfg: dict[str, Any],
    override: str = "",
    workspace_override: str = "",
) -> Path:
    """Resolve workspace-registry.yaml path from flag, env var, config, or workspace_root."""
    if override and override.strip():
        return Path(os.path.abspath(os.path.expanduser(override.strip())))
    env_val = os.environ.get("HERDR_WORKSPACE_REGISTRY", "").strip()
    if env_val:
        return Path(os.path.abspath(os.path.expanduser(env_val)))
    if DEFAULT_REGISTRY_PATH != _INITIAL_REGISTRY_PATH:
        return DEFAULT_REGISTRY_PATH
    cfg_reg = str(cfg.get("registry_path") or "").strip()
    if cfg_reg:
        return Path(os.path.abspath(os.path.expanduser(cfg_reg)))
    ws_root = resolve_workspace_root(cfg, workspace_override)
    return Path(ws_root) / ".agents" / "workspace-registry.yaml"


def discover_git_repos(workspace_root: str, max_depth: int = 3) -> list[dict[str, str]]:
    """Scan workspace_root for git repositories up to max_depth."""
    root = Path(os.path.abspath(os.path.expanduser(workspace_root)))
    if not root.is_dir():
        return []
    skip_names = {".agents", ".git", "node_modules", ".venv", "venv", "__pycache__", "vault"}
    found: list[dict[str, str]] = []
    root_depth = len(root.parts)
    for cur_dir, dirnames, _ in os.walk(root):
        cur = Path(cur_dir)
        depth = len(cur.parts) - root_depth
        if ".git" in dirnames and cur != root:
            found.append(
                {
                    "key": cur.name,
                    "name": cur.name,
                    "slug": slugify_project_name(cur.name),
                    "path": str(cur),
                }
            )
            dirnames[:] = []
            continue
        if depth >= max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in skip_names and not d.startswith("."))
    return sorted(found, key=lambda item: item["name"].lower())


def _yaml_scalar(value: str) -> str:
    """Serialize a YAML scalar safely using double quotes when needed."""
    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return '""'
    if re.fullmatch(r"[A-Za-z0-9_./~-]+", text):
        return text
    return json.dumps(text, ensure_ascii=False)


def _format_project_yaml_block(key: str, entry: dict[str, str]) -> list[str]:
    lines = [
        f"  {key}:",
        f"    name: {_yaml_scalar(entry['name'])}",
        f"    path: {_yaml_scalar(entry['path'])}",
    ]
    if entry.get("description"):
        lines.append(f"    description: {_yaml_scalar(entry['description'])}")
    lines.append(f"    status: {_yaml_scalar(entry.get('status') or 'active')}")
    return lines


def _edit_registry_text(
    raw: str,
    key: str,
    entry: dict[str, str] | None,
    workspace_root: str,
) -> str:
    """Insert, update, or remove a project block without touching sibling entries or nested metadata."""
    lines = raw.splitlines()
    proj_idx = next((i for i, ln in enumerate(lines) if ln.strip() == "projects:" and len(ln) == len(ln.lstrip())), None)
    if proj_idx is None:
        if entry is None:
            return raw
        out = lines[:]
        if not any(ln.startswith("workspace_root:") for ln in out):
            out.append(f"workspace_root: {_yaml_scalar(workspace_root)}")
        out.append("projects:")
        out.extend(_format_project_yaml_block(key, entry))
        return "\n".join(out) + "\n"

    # Locate projects section end (next top-level key at indent 0, or EOF)
    sec_end = len(lines)
    for i in range(proj_idx + 1, len(lines)):
        if lines[i].strip() and not lines[i].startswith(" "):
            sec_end = i
            break

    # Locate existing `  <key>:` block inside projects
    block_start = None
    block_end = None
    target_prefix = f"  {key}:"
    for i in range(proj_idx + 1, sec_end):
        ln = lines[i]
        stripped = ln.strip()
        indent = len(ln) - len(ln.lstrip(" "))
        if indent == 2 and stripped.endswith(":"):
            if block_start is not None:
                block_end = i
                break
            if ln.rstrip() == target_prefix:
                block_start = i
    if block_start is not None and block_end is None:
        block_end = sec_end

    if entry is None:
        if block_start is None:
            return raw
        out = lines[:block_start] + lines[block_end:]
        return ("\n".join(out).rstrip() + "\n") if out else ""

    new_block = _format_project_yaml_block(key, entry)
    if block_start is not None:
        # Preserve nested keys such as `clickup:` or `repos:` when updating an existing entry
        preserved = [ln for ln in lines[block_start + 1 : block_end] if (len(ln) - len(ln.lstrip(" "))) >= 4 and not re.match(r"^\s{4}(name|path|description|status)\s*:", ln)]
        out = lines[:block_start] + new_block + preserved + lines[block_end:]
        return "\n".join(out).rstrip() + "\n"

    out = lines[:sec_end] + new_block + lines[sec_end:]
    return "\n".join(out).rstrip() + "\n"


def register_project(
    registry_path: Path,
    name: str,
    path: str,
    description: str = "",
    status: str = "active",
    workspace_root: str = "",
) -> dict[str, str]:
    """Add or update a project entry in workspace-registry.yaml."""
    abs_path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(abs_path):
        raise ValueError(f"Project directory does not exist: {abs_path}")
    clean_name = (name or Path(abs_path).name).strip()
    if not clean_name:
        raise ValueError("Project name must not be empty")
    key = re.sub(r"[^A-Za-z0-9._-]+", "-", clean_name).strip("-") or "project"
    slug = slugify_project_name(clean_name)
    entry = {
        "key": key,
        "name": clean_name,
        "slug": slug,
        "path": abs_path,
        "status": (status or "active").strip(),
        "description": (description or "").strip(),
    }

    registry_path.parent.mkdir(parents=True, exist_ok=True)
    ws_val = workspace_root or str(Path(abs_path).parent)
    raw = registry_path.read_text(encoding="utf-8") if registry_path.is_file() else ""
    updated = _edit_registry_text(raw, key, entry, ws_val)
    tmp = registry_path.with_suffix(".yaml.tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, registry_path)
    return entry


def unregister_project(registry_path: Path, identifier: str) -> dict[str, str] | None:
    """Remove a project matching key, name, or slug from workspace-registry.yaml."""
    if not registry_path.is_file():
        return None
    target = (identifier or "").strip()
    if not target:
        return None
    projects = parse_workspace_registry(registry_path)
    match = next(
        (p for p in projects if target in (p["key"], p["name"], p["slug"])),
        None,
    )
    if not match:
        return None
    raw = registry_path.read_text(encoding="utf-8")
    updated = _edit_registry_text(raw, match["key"], None, "")
    tmp = registry_path.with_suffix(".yaml.tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, registry_path)
    return match


def herdr_app_bin() -> str:
    return find_executable("herdr-app", "HERDR_APP_BIN") or os.path.expanduser("~/.local/bin/herdr-app")


def hc_bin() -> str:
    return find_executable("herdr-core", "HC_BIN") or os.path.expanduser("~/.local/bin/herdr-core")


def herdr_tui_bin() -> str:
    return (
        find_executable("herdr", "HERDR_BIN_PATH")
        or find_executable("herdr", "HERDR_BIN")
        or "/opt/homebrew/bin/herdr"
    )


def resolve_transport(requested: str = "", cfg: dict[str, Any] | None = None) -> str:
    """Resolve active UI transport ('app' for herdr-app/hc, 'tui' for herdr TUI)."""
    raw = (
        requested
        or os.environ.get("HERDR_TEAM_TRANSPORT", "")
        or str((cfg or {}).get("transport") or "")
        or "auto"
    ).strip().lower()
    if raw in ("app", "tui", "rex"):
        return raw
    if raw != "auto":
        raise ValueError(f"Unsupported transport '{raw}'. Choose: auto, app, tui, rex")
    if (
        os.environ.get("HERDR_PANE_ID")
        or os.environ.get("HERDR_WORKSPACE_ID")
        or os.environ.get("HERDR_PLUGIN_ROOT")
    ) and not os.environ.get("HC_TERMINAL_ID"):
        return "tui"
    if os.environ.get("HC_TERMINAL_ID"):
        return "app"
    if os.environ.get("REX_BLOCK"):
        return "rex"
    tui = find_executable("herdr", "HERDR_BIN_PATH") or find_executable("herdr", "HERDR_BIN")
    has_app = bool(
        find_executable("herdr-core", "HC_BIN")
        or find_executable("herdr-app", "HERDR_APP_BIN")
        or os.path.isfile(hc_bin())
        or os.path.isfile(herdr_app_bin())
    )
    if tui:
        try:
            proc = subprocess.run([tui, "status", "server"], capture_output=True, text=True, timeout=3)
            if proc.returncode == 0 and "status: running" in (proc.stdout + proc.stderr):
                return "tui"
        except (subprocess.TimeoutExpired, OSError):
            pass
    if has_app:
        return "app"
    if tui:
        return "tui"
    return "app"


def run_json_cmd(cmd: list[str], timeout: float = 15.0) -> dict[str, Any]:
    """Run a Herdr App/Core/TUI command and return parsed JSON."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Command timed out after {timeout:g}s: {' '.join(cmd)}") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Command failed: {' '.join(cmd)}")
    text = proc.stdout.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def _tui_unwrap(data: dict[str, Any]) -> dict[str, Any]:
    """Unwrap `{id, result}` wrapper returned by `herdr` socket CLI commands."""
    res = data.get("result")
    return res if isinstance(res, dict) else data


def tui_run_json(args: list[str], herdr: str | None = None) -> dict[str, Any]:
    """Run a `herdr` TUI socket CLI command and return its unwrapped `.result` dict."""
    bin_path = herdr or herdr_tui_bin()
    return _tui_unwrap(run_json_cmd([bin_path, *args]))


def tui_find_workspace(label: str, herdr: str | None = None) -> dict[str, Any] | None:
    """Return matching WorkspaceInfo dict from `herdr workspace list`, or None."""
    try:
        res = tui_run_json(["workspace", "list"], herdr)
    except RuntimeError:
        return None
    for ws in res.get("workspaces") or []:
        if str(ws.get("label") or "") == label:
            return ws
    return None


def tui_open_tab_or_workspace(
    space_label: str,
    tab_label: str,
    cwd: str,
    cmd_argv: list[str],
    focus: bool = True,
    herdr: str | None = None,
) -> tuple[str, str, str]:
    """Ensure a TUI workspace exists for space_label, open a tab inside it, and run cmd_argv."""
    focus_flag = "--focus" if focus else "--no-focus"
    ws = tui_find_workspace(space_label, herdr)
    if ws and ws.get("workspace_id"):
        workspace_id = str(ws["workspace_id"])
        res = tui_run_json(
            ["tab", "create", "--workspace", workspace_id, "--cwd", cwd, "--label", tab_label, focus_flag],
            herdr,
        )
        tab_id = str((res.get("tab") or {}).get("tab_id") or "")
        pane_id = str((res.get("root_pane") or {}).get("pane_id") or "")
    else:
        res = tui_run_json(
            ["workspace", "create", "--cwd", cwd, "--label", space_label, focus_flag],
            herdr,
        )
        workspace_id = str((res.get("workspace") or {}).get("workspace_id") or "")
        tab_id = str((res.get("tab") or {}).get("tab_id") or "")
        pane_id = str((res.get("root_pane") or {}).get("pane_id") or "")
        if tab_id and tab_label:
            try:
                tui_run_json(["tab", "rename", tab_id, tab_label], herdr)
            except RuntimeError:
                pass
    if not pane_id:
        raise RuntimeError(f"herdr did not return a pane_id when opening workspace '{space_label}'")
    if tab_label:
        try:
            tui_run_json(["pane", "rename", pane_id, tab_label], herdr)
        except RuntimeError:
            pass
    tui_run_json(["pane", "run", pane_id, shlex.join(cmd_argv)], herdr)
    return workspace_id, tab_id, pane_id


def tui_split_and_run(
    cwd: str,
    cmd_argv: list[str],
    direction: str = "right",
    target_pane: str = "",
    label: str = "",
    focus: bool = False,
    herdr: str | None = None,
) -> str:
    """Split a Herdr TUI pane and launch cmd_argv inside the new pane."""
    args = ["pane", "split", "--direction", direction, "--cwd", cwd, "--focus" if focus else "--no-focus"]
    if target_pane:
        args += ["--pane", target_pane]
    elif os.environ.get("HERDR_PANE_ID"):
        args += ["--current"]
    res = tui_run_json(args, herdr)
    pane_id = str((res.get("pane") or {}).get("pane_id") or "")
    if not pane_id:
        raise RuntimeError("herdr pane split did not return a pane_id")
    if label:
        try:
            tui_run_json(["pane", "rename", pane_id, label], herdr)
        except RuntimeError:
            pass
    tui_run_json(["pane", "run", pane_id, shlex.join(cmd_argv)], herdr)
    return pane_id


# ---------------------------------------------------------------------------
# Rex transport (Superlogical Rex). Mapping: Rex session = team space,
# Rex window = tab, Rex block = pane. The controller id is $REX_BLOCK.
# ---------------------------------------------------------------------------

REX_DEFAULT_BIN = (
    "~/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/"
    "Rex Server.app/Contents/MacOS/rex"
)


def rex_bin() -> str:
    found = find_executable("rex", "REX_BIN")
    if found:
        return found
    default = os.path.expanduser(REX_DEFAULT_BIN)
    return default if os.path.isfile(default) else "rex"


def rex_json(args: list[str], rex: str | None = None) -> dict[str, Any]:
    """Run a `rex` command and return parsed JSON (callers pass --json)."""
    return run_json_cmd([rex or rex_bin(), *args])


def rex_find_session(label: str, rex: str | None = None) -> str:
    """Return the session id whose label equals `label`, or ''."""
    try:
        res = rex_json(["ls", "--json"], rex)
    except RuntimeError:
        return ""
    for sess in res.get("sessions") or []:
        if str(sess.get("label") or "") == label:
            return str(sess.get("session_id") or "")
    return ""


def rex_first_block(res: dict[str, Any]) -> str:
    ids = res.get("block_ids") or []
    if not ids:
        for win in res.get("initial_windows") or []:
            ids = win.get("block_ids") or []
            if ids:
                break
    return str(ids[0]) if ids else ""


def rex_open_tab_or_session(
    space_label: str,
    tab_label: str,
    cwd: str,
    cmd_argv: list[str],
    focus: bool = True,
    rex: str | None = None,
) -> tuple[str, str, str]:
    """Ensure a Rex session exists for space_label, open a window in it running cmd_argv.

    Returns (session_id, window_id, block_id).
    """
    session_id = rex_find_session(space_label, rex)
    if session_id:
        args = ["run", "-s", session_id, "--cwd", cwd, "--interactive", "--json"]
        if tab_label:
            args += ["--label", tab_label]
        if not focus:
            args += ["--focus=false"]
        res = rex_json([*args, "--", *cmd_argv], rex)
        window_id = str(res.get("window_id") or "")
    else:
        args = ["new", space_label, "--cwd", cwd, "--interactive", "--json"]
        if tab_label:
            args += ["--window", tab_label]
        res = rex_json([*args, "--", *cmd_argv], rex)
        session_id = str(res.get("session_id") or "")
        wins = res.get("initial_windows") or []
        window_id = str((wins[0] if wins else {}).get("window_id") or "")
    block_id = rex_first_block(res)
    if not block_id:
        raise RuntimeError(f"rex did not return a block id when opening session '{space_label}'")
    if tab_label:
        try:
            rex_json(["block", "rename", block_id, tab_label], rex)
        except RuntimeError:
            pass
    return session_id, window_id, block_id


def rex_split_and_run(
    cwd: str,
    cmd_argv: list[str],
    direction: str = "right",
    target_block: str = "",
    label: str = "",
    focus: bool = False,
    rex: str | None = None,
) -> str:
    """Split a Rex block and launch cmd_argv inside the new block. Returns the block id."""
    args = ["split", "--split", direction, "--cwd", cwd, "--interactive", "--json"]
    anchor = target_block or os.environ.get("REX_BLOCK", "")
    if anchor:
        args += ["-b", anchor]
    if label:
        args += ["--label", label]
    if not focus:
        args += ["--focus=false"]
    res = rex_json([*args, "--", *cmd_argv], rex)
    block_id = rex_first_block(res)
    if not block_id:
        raise RuntimeError("rex split did not return a block id")
    return block_id


def rex_send_message_cmd(controller: str, message: str = "<message>") -> str:
    """Shell snippet an agent runs to push a message to the controller block."""
    return f'rex send -b {controller} "{message}" && rex send-key -b {controller} enter'


def sessions_file() -> Path:
    state_dir = DEFAULT_STATE_DIR if DEFAULT_STATE_DIR != _INITIAL_STATE_DIR else default_state_dir()
    return state_dir / "sessions.json"


def resolve_vault_paths(
    cfg: dict[str, Any],
    vault_override: str = "",
    log_override: str = "",
    workspace_override: str = "",
) -> tuple[str, str]:
    """Return expanded (vault_path, activity_log) from overrides, env vars, or config."""
    ws_root = resolve_workspace_root(cfg, workspace_override)
    raw_vault = (
        vault_override
        or os.environ.get("HERDR_TEAM_VAULT_PATH", "")
        or str(cfg.get("vault_path") or "")
    ).strip()
    vault_path = (
        os.path.abspath(os.path.expanduser(raw_vault))
        if raw_vault
        else os.path.join(ws_root, "vault")
    )
    raw_log = (
        log_override
        or os.environ.get("HERDR_VAULT_LOG", "")
        or os.environ.get("HERDR_TEAM_ACTIVITY_LOG", "")
        or str(cfg.get("activity_log") or "")
    ).strip()
    activity_log = (
        os.path.abspath(os.path.expanduser(raw_log))
        if raw_log
        else os.path.join(vault_path, "log.md")
    )
    return vault_path, activity_log


def _resolve_vault_root(vault_path: str) -> Path:
    try:
        vault = Path(vault_path).expanduser().resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"Vault directory not found or inaccessible: {vault_path}") from exc
    if not vault.is_dir():
        raise ValueError(f"Vault path is not a directory: {vault}")
    return vault


def validate_vault_read_scope(vault_path: str, scope: str) -> str:
    """Validate that scope is a readable descendant path inside vault_path (never the root itself)."""
    if not scope or not scope.strip():
        raise ValueError("--vault-read-scope is required when --knowledge-source vault")
    vault = _resolve_vault_root(vault_path)
    requested = Path(scope.strip()).expanduser()
    try:
        resolved = (requested if requested.is_absolute() else vault / requested).resolve(strict=True)
        resolved.relative_to(vault)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Vault read scope must exist inside vault root ({vault}): {scope}") from exc
    if resolved == vault:
        raise ValueError("Vault read scope must target a specific subdirectory or file, not the entire vault root")
    if not os.access(resolved, os.R_OK):
        raise ValueError(f"Vault read scope is not readable: {resolved}")
    return str(resolved)


def validate_vault_write_scope(vault_path: str, scope: str, activity_log: str = "") -> str:
    """Validate that a writable note/log target stays strictly inside vault_path."""
    vault = _resolve_vault_root(vault_path)
    raw = (scope or activity_log or "").strip()
    if not raw:
        raise ValueError("--vault-write-scope (or configured activity_log) is required")
    requested = Path(raw).expanduser()
    candidate = requested if requested.is_absolute() else vault / requested
    try:
        resolved = candidate.resolve(strict=False)
        resolved.relative_to(vault)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Vault write scope must stay inside vault root ({vault}): {raw}") from exc
    if resolved == vault:
        raise ValueError("Vault write scope must target a specific note, log.md, or subdirectory inside vault")
    if resolved.parent == vault:
        allowed_root = {"log.md", "index.md", "AGENTS.md"}
        if activity_log:
            act_path = Path(activity_log).expanduser().resolve(strict=False)
            if act_path.parent == vault:
                allowed_root.add(act_path.name)
        if resolved.name not in allowed_root:
            raise ValueError(
                f"Vault concept notes must live inside a category directory (e.g. projects/<slug>/, knowledge/, meetings/, logs/), not at vault root: {resolved.name}"
            )
    if resolved.suffix and resolved.suffix.lower() not in (".md", ".markdown", ".txt"):
        raise ValueError(f"Vault write scope only permits Markdown/text files: {resolved}")
    return str(resolved)


def _parse_yaml_frontmatter(text: str) -> tuple[dict[str, str], int, str]:
    """Parse minimal YAML frontmatter from text; returns (fields, body_start_idx, error)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, 0, "missing YAML frontmatter"
    try:
        closing = lines.index("---", 1)
    except ValueError:
        return {}, 0, "unterminated YAML frontmatter"
    fields: dict[str, str] = {}
    for line in lines[1:closing]:
        if ":" in line and not line.startswith(" ") and not line.startswith("-"):
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip().strip("\"'")
    return fields, closing + 1, ""


def _parse_iso_log_sections(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]], list[str]]:
    """Split OKF log lines into (preamble, [(heading, body_lines)], invalid_headings)."""
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    invalid: list[str] = []
    cur_heading = ""
    cur_body: list[str] = []
    for line in lines:
        if line.startswith("## "):
            if cur_heading:
                sections.append((cur_heading, cur_body))
            cur_heading = line[3:].strip()
            cur_body = []
            try:
                date.fromisoformat(cur_heading)
            except ValueError:
                invalid.append(cur_heading)
        elif cur_heading:
            cur_body.append(line)
        else:
            preamble.append(line)
    if cur_heading:
        sections.append((cur_heading, cur_body))
    return preamble, sections, invalid


def lint_vault(vault_path: str, activity_log: str = "", max_log_lines: int = 500) -> dict[str, Any]:
    """Validate OKF frontmatter/date-order contract and Vault directory hygiene."""
    root = Path(os.path.abspath(os.path.expanduser(vault_path)))
    if not root.is_dir():
        return {"ok": False, "vault_path": str(root), "errors": [f"Vault directory missing: {root}"], "warnings": [], "stats": {}}

    log_path = Path(os.path.abspath(os.path.expanduser(activity_log))) if activity_log else (root / "log.md")
    skip = {".git", ".obsidian", ".trash", "node_modules", "__pycache__"}
    errors: list[str] = []
    warnings: list[str] = []
    stray_root: list[str] = []
    concept_count = 0
    log_lines_count = 0

    for cur_dir, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith(".") or Path(fname).suffix.lower() != ".md":
                continue
            fpath = Path(cur_dir) / fname
            rel = str(fpath.relative_to(root))
            try:
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError as exc:
                errors.append(f"{rel}: unreadable ({exc})")
                continue

            if fpath.name == "index.md":
                if lines and lines[0].strip() == "---":
                    errors.append(f"{rel}: reserved index.md must not have YAML frontmatter")
                continue

            if fpath == log_path or fpath.name == "log.md":
                log_lines_count = len(lines)
                if lines and lines[0].strip() == "---":
                    errors.append(f"{rel}: reserved log.md must not have YAML frontmatter")
                _, sections, invalid = _parse_iso_log_sections(lines)
                for bad in invalid:
                    errors.append(f"{rel}: log date heading must use YYYY-MM-DD (got '{bad}')")
                valid_dates = [h for h, _ in sections if h not in invalid]
                if not sections and any(l.strip() for l in lines):
                    errors.append(f"{rel}: log.md must contain at least one ## YYYY-MM-DD heading")
                if valid_dates != sorted(valid_dates, reverse=True):
                    errors.append(f"{rel}: log date headings are not strictly newest-first")
                if len(valid_dates) != len(set(valid_dates)):
                    warnings.append(f"{rel}: contains duplicate ## YYYY-MM-DD headings ({len(valid_dates) - len(set(valid_dates))} duplicates)")
                if log_lines_count > max_log_lines:
                    warnings.append(f"{rel}: {log_lines_count} lines exceeds {max_log_lines} (recommend `ht vault archive --apply`)")
                continue

            if fpath.name in {"AGENTS.md", "README.md"}:
                continue

            concept_count += 1
            if fpath.parent == root:
                stray_root.append(rel)
            fields, _, err = _parse_yaml_frontmatter("\n".join(lines))
            if err:
                errors.append(f"{rel}: {err}")
            elif not (fields.get("type") or "").strip():
                errors.append(f"{rel}: frontmatter `type:` is missing or empty")

    if stray_root:
        warnings.append(f"Concept files at vault root should move into projects/<slug>/ or knowledge/: {', '.join(stray_root[:8])}")
    for legacy in ("daily", "notes"):
        if (root / legacy).is_dir():
            warnings.append(f"Legacy directory '{legacy}/' present; prefer projects/<slug>/, logs/, meetings/, knowledge/")

    return {
        "ok": len(errors) == 0,
        "vault_path": str(root),
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "concept_files": concept_count,
            "log_lines": log_lines_count,
            "stray_root_files": len(stray_root),
        },
    }


def _merge_date_sections(sections: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    merged: dict[str, list[str]] = {}
    for d_str, body in sections:
        cleaned = list(body)
        while cleaned and not cleaned[0].strip():
            cleaned.pop(0)
        while cleaned and not cleaned[-1].strip():
            cleaned.pop()
        if d_str not in merged:
            merged[d_str] = cleaned
        elif cleaned:
            if merged[d_str]:
                merged[d_str].append("")
            merged[d_str].extend(cleaned)
    return sorted(merged.items(), key=lambda kv: kv[0], reverse=True)


def archive_vault_log(
    vault_path: str,
    activity_log: str = "",
    keep_days: int = 30,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Rotate older OKF log.md entries into monthly logs/archive/YYYY-MM.md files cleanly."""
    root = _resolve_vault_root(vault_path)
    log_path = Path(os.path.abspath(os.path.expanduser(activity_log))) if activity_log else (root / "log.md")
    if not log_path.is_file():
        return {"log_path": str(log_path), "dry_run": dry_run, "kept_dates": 0, "archived_dates": 0, "archives": []}

    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    _, raw_sections, invalid = _parse_iso_log_sections(lines)
    if invalid:
        raise ValueError(f"Cannot archive {log_path}: non-ISO ## headings present ({', '.join(invalid[:3])})")
    if not raw_sections:
        return {"log_path": str(log_path), "dry_run": dry_run, "kept_dates": 0, "archived_dates": 0, "archives": []}

    merged = _merge_date_sections(raw_sections)
    newest_dt = date.fromisoformat(merged[0][0])
    cutoff_str = (newest_dt - timedelta(days=max(0, keep_days))).isoformat()

    kept = [(d, b) for d, b in merged if d >= cutoff_str]
    older = [(d, b) for d, b in merged if d < cutoff_str]
    if not kept and merged:
        newest_month = merged[0][0][:7]
        kept = [(d, b) for d, b in merged if d[:7] == newest_month]
        older = [(d, b) for d, b in merged if d[:7] != newest_month]

    by_month: dict[str, list[tuple[str, list[str]]]] = {}
    for d, b in older:
        by_month.setdefault(d[:7], []).append((d, b))

    archive_summaries: list[dict[str, Any]] = []
    archive_dir = root / "logs" / "archive"
    for ym, month_sections in sorted(by_month.items(), reverse=True):
        target = archive_dir / f"{ym}.md"
        combined_sections = list(month_sections)
        if target.is_file():
            ex_text = target.read_text(encoding="utf-8", errors="replace")
            _, ex_body_start, _ = _parse_yaml_frontmatter(ex_text)
            _, ex_sections, _ = _parse_iso_log_sections(ex_text.splitlines()[ex_body_start:])
            combined_sections.extend(ex_sections)
        merged_month = _merge_date_sections(combined_sections)
        archive_summaries.append({"file": str(target), "period": ym, "dates": len(merged_month)})
        if not dry_run:
            archive_dir.mkdir(parents=True, exist_ok=True)
            out_lines = [
                "---",
                "type: activity-log-archive",
                f"period: {ym}",
                "source: log.md",
                "---",
                "",
                f"# Update Log Archive — {ym}",
                "",
            ]
            for d_str, body in merged_month:
                out_lines.append(f"## {d_str}")
                out_lines.extend([""] + body if body else [])
                out_lines.append("")
            target.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")

    if not dry_run:
        log_out = ["# Update Log", ""]
        if archive_summaries or archive_dir.is_dir():
            log_out.extend(["> Older entries archived under `logs/archive/YYYY-MM.md`.", ""])
        for d_str, body in kept:
            log_out.append(f"## {d_str}")
            log_out.extend([""] + body if body else [])
            log_out.append("")
        log_path.write_text("\n".join(log_out).rstrip() + "\n", encoding="utf-8")

    return {
        "log_path": str(log_path),
        "dry_run": dry_run,
        "before_lines": len(lines),
        "kept_dates": len(kept),
        "archived_dates": len(older),
        "archives": archive_summaries,
    }


def init_vault(vault_path: str, activity_log: str = "") -> dict[str, str]:
    """Initialize vault directory and reserved OKF log.md if missing."""
    vpath = Path(vault_path).expanduser()
    vpath.mkdir(parents=True, exist_ok=True)
    log_path = Path(activity_log).expanduser() if activity_log else (vpath / "log.md")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    created_log = False
    if not log_path.exists():
        log_path.write_text("# Update Log\n", encoding="utf-8")
        created_log = True
    return {
        "vault_path": str(vpath.resolve()),
        "activity_log": str(log_path.resolve()),
        "created_log": "yes" if created_log else "existing",
    }


def describe_vault_layout(vault_path: str, max_entries: int = 30) -> list[str]:
    """Return a compact sorted listing of top-level folders/files (depth<=2) inside vault_path."""
    root = Path(os.path.abspath(os.path.expanduser(vault_path)))
    if not root.is_dir():
        return []
    skip = {".git", ".obsidian", ".trash", "node_modules", "__pycache__"}
    entries: list[str] = []
    try:
        for child in sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if child.name in skip or child.name.startswith("."):
                continue
            if child.is_dir():
                entries.append(f"{child.name}/")
                try:
                    for sub in sorted(child.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                        if sub.name in skip or sub.name.startswith("."):
                            continue
                        entries.append(f"{child.name}/{sub.name}{'/' if sub.is_dir() else ''}")
                        if len(entries) >= max_entries:
                            return entries
                except OSError:
                    pass
            else:
                entries.append(child.name)
            if len(entries) >= max_entries:
                break
    except OSError:
        return []
    return entries


def search_vault(vault_path: str, query: str, max_hits: int = 30) -> list[dict[str, Any]]:
    """Search filenames, headings, frontmatter, and text across Markdown/text notes, prioritizing concept notes over logs."""
    root = Path(os.path.abspath(os.path.expanduser(vault_path)))
    if not root.is_dir():
        return []
    needle = (query or "").strip().lower()
    if not needle:
        return []
    skip = {".git", ".obsidian", ".trash", "node_modules", "__pycache__"}
    allowed_ext = {".md", ".markdown", ".txt", ".yaml", ".yml"}
    concept_hits: list[dict[str, Any]] = []
    log_hits: list[dict[str, Any]] = []
    for cur_dir, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            fpath = Path(cur_dir) / fname
            if fpath.suffix.lower() not in allowed_ext:
                continue
            rel = str(fpath.relative_to(root))
            is_log_file = fname == "log.md" or rel.startswith("logs/")
            bucket = log_hits if is_log_file else concept_hits
            if len(concept_hits) >= max_hits and is_log_file:
                continue
            if needle in rel.lower():
                bucket.append({"file": rel, "path": str(fpath), "line": 0, "snippet": f"[path match] {rel}"})
            try:
                with fpath.open("r", encoding="utf-8", errors="ignore") as handle:
                    for lineno, line in enumerate(handle, start=1):
                        if needle in line.lower():
                            bucket.append(
                                {
                                    "file": rel,
                                    "path": str(fpath),
                                    "line": lineno,
                                    "snippet": line.strip()[:180],
                                }
                            )
                            if len(bucket) >= max_hits:
                                break
            except OSError:
                continue
    return (concept_hits + log_hits)[:max_hits]


def _slug_aliases(slug: str, name: str = "") -> list[str]:
    raw = [slug, name]
    aliases: list[str] = []
    for item in raw:
        val = (item or "").strip().lower()
        if not val:
            continue
        for cand in (val, val.replace("_", "-"), val.replace("-", "_")):
            if len(cand) >= 2 and cand not in aliases:
                aliases.append(cand)
    return aliases


def _pending_reason(text: str) -> str:
    low = (text or "").lower()
    markers = (
        ("draft", "draft"),
        ("awaiting", "awaiting confirmation"),
        ("unanswered", "open questions unanswered"),
        ("open items", "open items remain"),
        ("follow-up", "follow-up pending"),
        ("not pushed", "local commits not pushed"),
        ("still a draft", "draft MR/PR"),
        ("open and", "open MR/PR"),
        ("pending", "pending"),
        ("todo", "todo"),
        ("- [ ]", "unchecked TODO"),
    )
    hits = [label for tok, label in markers if tok in low]
    return ", ".join(hits[:2])


def _extract_log_entries(
    log_file: Path,
    aliases: list[str] | None = None,
    max_entries: int = 5,
    max_scan_lines: int = 0,
) -> list[dict[str, str]]:
    if not log_file.is_file():
        return []
    try:
        lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if max_scan_lines > 0:
        lines = lines[:max_scan_lines]

    entries: list[dict[str, str]] = []
    cur_date = ""
    cur_heading = ""
    cur_lines: list[str] = []

    def _flush() -> None:
        if not cur_heading:
            return
        body = "\n".join(cur_lines)
        hay = f"{cur_heading}\n{body}".lower()
        if aliases and not any(a in hay for a in aliases):
            return
        fields: dict[str, str] = {}
        for ln in cur_lines:
            m = re.match(r"^\s*-\s*\*\*(Task|Verdict|Branches/commits|Files)\*\*:?\s*(.+)$", ln, re.I)
            if not m:
                m = re.match(r"^\s*-\s*\*\*(Task|Verdict|Branches/commits|Files):\*\*\s*(.+)$", ln, re.I)
            if m:
                fields[m.group(1).lower()] = m.group(2).strip()
        summary = fields.get("verdict") or fields.get("task") or (cur_lines[0].strip() if cur_lines else cur_heading)
        entries.append(
            {
                "date": cur_date,
                "heading": cur_heading,
                "task": fields.get("task", "")[:220],
                "verdict": fields.get("verdict", "")[:220],
                "branches": fields.get("branches/commits", "")[:160],
                "files": fields.get("files", "")[:180],
                "pending": _pending_reason(f"{cur_heading}\n{summary}\n{fields.get('task', '')}\n{fields.get('verdict', '')}"),
                "source": log_file.name,
            }
        )

    for ln in lines:
        if ln.startswith("## "):
            _flush()
            cur_heading = ""
            cur_lines = []
            cur_date = ln[3:].strip()
            if len(entries) >= max_entries:
                break
        elif ln.startswith("### "):
            _flush()
            if len(entries) >= max_entries:
                cur_heading = ""
                break
            cur_heading = ln[4:].strip()
            cur_lines = []
        elif cur_heading:
            cur_lines.append(ln)
    if len(entries) < max_entries:
        _flush()
    return entries[:max_entries]


def _scan_note_metadata(fpath: Path, rel: str) -> dict[str, Any]:
    try:
        lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    fields, body_start, _ = _parse_yaml_frontmatter("\n".join(lines[:40]))
    todos = [ln.strip()[6:].strip()[:120] for ln in lines[body_start : body_start + 120] if ln.strip().startswith("- [ ]")][:5]
    title = fields.get("title", "")
    if not title:
        for ln in lines[body_start : body_start + 15]:
            if ln.startswith("# "):
                title = ln[2:].strip()
                break
    return {
        "file": rel,
        "type": fields.get("type", ""),
        "project": fields.get("project", ""),
        "date": fields.get("date", ""),
        "status": fields.get("status", ""),
        "title": title,
        "todos": todos,
    }


def recall_project_memory(
    vault_path: str,
    activity_log: str = "",
    project_slug: str = "",
    project_name: str = "",
    max_entries: int = 5,
) -> dict[str, Any]:
    """Recall structured OKF notes, index.md, open TODOs, and newest log entries for a project."""
    root = Path(os.path.abspath(os.path.expanduser(vault_path)))
    log_path = Path(os.path.abspath(os.path.expanduser(activity_log))) if activity_log else (root / "log.md")
    if not root.is_dir():
        return {"project": project_slug, "vault_exists": False, "index_file": "", "notes": [], "knowledge": [], "recent_logs": [], "open_items": []}

    aliases = _slug_aliases(project_slug, project_name)
    skip = {".git", ".obsidian", ".trash", "node_modules", "__pycache__"}
    notes: list[dict[str, Any]] = []
    knowledge: list[dict[str, Any]] = []
    index_file = ""

    for cur_dir, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith(".") or Path(fname).suffix.lower() != ".md":
                continue
            fpath = Path(cur_dir) / fname
            if fpath == log_path or fname in {"log.md", "AGENTS.md", "README.md"}:
                continue
            rel = str(fpath.relative_to(root))
            if rel.startswith("logs/"):
                continue
            meta = _scan_note_metadata(fpath, rel)
            if not meta:
                continue
            proj_field = (meta.get("project") or "").lower()
            hay = f"{rel.lower()} {proj_field} {(meta.get('title') or '').lower()}"
            matched = any(a in hay for a in aliases) if aliases else False
            if not matched:
                continue
            if rel.startswith("knowledge/"):
                knowledge.append(meta)
            else:
                if fname == "index.md" and not index_file:
                    index_file = rel
                notes.append(meta)

    notes.sort(key=lambda n: (0 if n["file"].endswith("/index.md") else 1, -(len(n.get("date") or "")), n.get("date") or ""), reverse=False)
    recent_logs = _extract_log_entries(log_path, aliases=aliases, max_entries=max_entries)
    if len(recent_logs) < max_entries and (root / "logs" / "archive").is_dir():
        for arch in sorted((root / "logs" / "archive").glob("*.md"), reverse=True):
            need = max_entries - len(recent_logs)
            if need <= 0:
                break
            recent_logs.extend(_extract_log_entries(arch, aliases=aliases, max_entries=need))

    open_items: list[str] = []
    for n in notes:
        if "draft" in (n.get("status") or "").lower():
            open_items.append(f"draft note `{n['file']}` ({n.get('status')})")
        for td in n.get("todos") or []:
            open_items.append(f"TODO in `{n['file']}`: {td}")
    for entry in recent_logs:
        if entry.get("pending"):
            open_items.append(f"[{entry['date']}] {entry['pending']}: {entry.get('verdict') or entry.get('task') or entry['heading']}")

    return {
        "project": project_slug,
        "vault_exists": True,
        "index_file": index_file,
        "notes": notes[:10],
        "knowledge": knowledge[:5],
        "recent_logs": recent_logs,
        "open_items": open_items[:8],
    }


def _match_project_for_text(text: str, projects: list[dict[str, str]]) -> dict[str, str] | None:
    low = (text or "").lower()
    for p in projects:
        for alias in _slug_aliases(p.get("slug", ""), p.get("name", "")):
            if alias in low:
                return p
    return None


def collect_startup_digest(
    projects: list[dict[str, str]],
    vault_path: str,
    activity_log: str = "",
    max_items: int = 6,
) -> dict[str, Any]:
    """Collect active Swarm worktrees, recent pending Vault tasks, and Vault health for proactive Orchestrator startup."""
    worktrees: list[dict[str, str]] = []
    for wt_path, meta in load_tracked_worktrees().items():
        if not os.path.isdir(wt_path):
            continue
        dirty = bool(_git_run(["status", "--porcelain"], cwd=wt_path).stdout.strip())
        worktrees.append(
            {
                "project": (meta or {}).get("project", ""),
                "branch": (meta or {}).get("branch", ""),
                "instance": (meta or {}).get("instance", ""),
                "path": wt_path,
                "dirty": "yes" if dirty else "no",
            }
        )

    pending_items: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    root = Path(os.path.abspath(os.path.expanduser(vault_path)))
    log_path = Path(os.path.abspath(os.path.expanduser(activity_log))) if activity_log else (root / "log.md")

    for entry in _extract_log_entries(log_path, aliases=None, max_entries=16, max_scan_lines=450):
        if not entry.get("pending"):
            continue
        proj = _match_project_for_text(f"{entry['heading']} {entry.get('files', '')}", projects)
        slug = proj["slug"] if proj else entry["heading"].split("]")[0].lstrip("[")
        summary = entry.get("verdict") or entry.get("task") or entry["heading"]
        key = (slug, summary[:60])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        pending_items.append(
            {
                "project": slug,
                "registered": "yes" if proj else "no",
                "date": entry["date"],
                "reason": entry["pending"],
                "summary": summary[:180],
                "suggested_mode": "implement" if "draft" in entry["pending"] else "fix",
                "source": "log.md",
            }
        )
        if len(pending_items) >= max_items:
            break

    if len(pending_items) < max_items and (root / "projects").is_dir():
        proj_files = sorted((root / "projects").rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        for fpath in proj_files[:30]:
            rel = str(fpath.relative_to(root))
            meta = _scan_note_metadata(fpath, rel)
            if not meta:
                continue
            has_draft = "draft" in (meta.get("status") or "").lower()
            todos = meta.get("todos") or []
            if not has_draft and not todos:
                continue
            proj = _match_project_for_text(f"{rel} {meta.get('project', '')} {meta.get('title', '')}", projects)
            slug = proj["slug"] if proj else (meta.get("project") or rel.split("/")[1] if "/" in rel else rel)
            summary = f"{meta.get('title') or rel}" + (f" (TODO: {todos[0]})" if todos else f" ({meta.get('status')})")
            key = (slug, summary[:60])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            pending_items.append(
                {
                    "project": slug,
                    "registered": "yes" if proj else "no",
                    "date": meta.get("date", ""),
                    "reason": "unchecked TODO" if todos else "draft",
                    "summary": summary[:180],
                    "suggested_mode": "fix" if todos else "implement",
                    "source": rel,
                }
            )
            if len(pending_items) >= max_items:
                break

    vault_health = lint_vault(vault_path, activity_log) if root.is_dir() else {"ok": False, "errors": [], "warnings": ["Vault missing"], "stats": {}}
    return {
        "worktrees": worktrees,
        "pending_items": pending_items,
        "vault_health": {
            "ok": vault_health.get("ok", False),
            "errors_count": len(vault_health.get("errors") or []),
            "warnings": (vault_health.get("warnings") or [])[:3],
            "stats": vault_health.get("stats") or {},
        },
    }


def record_tracked_space(space_id: str, space_name: str, kind: str, transport: str = "app") -> None:
    if not space_id:
        return
    sf = sessions_file()
    sf.parent.mkdir(parents=True, exist_ok=True)
    data = _read_json_safe(sf)
    spaces = data.setdefault("spaces", {})
    spaces[space_id] = {"name": space_name, "kind": kind, "transport": transport}
    sf.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_tracked_spaces() -> set[str]:
    data = _read_json_safe(sessions_file())
    return set((data.get("spaces") or {}).keys())


def load_tracked_space_entries() -> dict[str, dict[str, str]]:
    data = _read_json_safe(sessions_file())
    spaces = data.get("spaces") or {}
    return spaces if isinstance(spaces, dict) else {}


def _prune_or_unlink_sessions(sf: Path, data: dict[str, Any]) -> None:
    if data.get("spaces") or data.get("worktrees"):
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        sf.unlink(missing_ok=True)


def clear_tracked_spaces(keep_control: bool = False) -> None:
    sf = sessions_file()
    if not sf.is_file():
        return
    data = _read_json_safe(sf)
    if keep_control:
        data["spaces"] = {k: v for k, v in (data.get("spaces") or {}).items() if (v or {}).get("kind") == "control"}
    else:
        data.pop("spaces", None)
    _prune_or_unlink_sessions(sf, data)


def sanitize_slug_part(text: str) -> str:
    """Normalize a branch/project/instance segment for safe filesystem paths and labels."""
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", (text or "").strip()).strip("-.")


def worktrees_base_dir() -> Path:
    return sessions_file().parent / "worktrees"


def preview_worktree_path(project: str, branch: str) -> Path:
    proj = sanitize_slug_part(project) or "project"
    br = sanitize_slug_part(branch.replace("/", "-")) or "swarm"
    return worktrees_base_dir() / proj / br


def _real_git_bin() -> str:
    return find_real_binary("git", "HERDR_REAL_GIT", str(ROOT_DIR / "bin" / "guard-bin")) or "/usr/bin/git"


def _git_run(args: list[str], cwd: str = "", timeout: float = 15.0, check: bool = False) -> subprocess.CompletedProcess[str]:
    cmd = [_real_git_bin()]
    if cwd:
        cmd.extend(["-C", cwd])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, check=check, timeout=timeout)


def record_tracked_worktree(
    repo_cwd: str,
    worktree_path: str,
    branch: str,
    project: str,
    instance: str = "",
    base_ref: str = "",
) -> None:
    sf = sessions_file()
    sf.parent.mkdir(parents=True, exist_ok=True)
    data = _read_json_safe(sf)
    wts = data.setdefault("worktrees", {})
    wts[str(worktree_path)] = {
        "repo": str(repo_cwd),
        "path": str(worktree_path),
        "branch": branch,
        "project": project,
        "instance": instance,
        "base_ref": base_ref,
    }
    sf.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_tracked_worktrees() -> dict[str, dict[str, str]]:
    data = _read_json_safe(sessions_file())
    wts = data.get("worktrees") or {}
    return wts if isinstance(wts, dict) else {}


def _remove_tracked_worktree(wt_path: str) -> None:
    sf = sessions_file()
    if not sf.is_file():
        return
    data = _read_json_safe(sf)
    wts = data.get("worktrees")
    if isinstance(wts, dict):
        wts.pop(str(wt_path), None)
        if not wts:
            data.pop("worktrees", None)
    _prune_or_unlink_sessions(sf, data)


def prepare_work_branch(cwd: str, work_branch: str) -> None:
    """Create or checkout a non-protected branch inside cwd."""
    if not work_branch:
        return
    if work_branch in PROTECTED_BRANCHES:
        raise ValueError(f"Refusing protected branch as --work-branch: {work_branch}")
    cur = _git_run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd, check=True).stdout.strip()
    if cur == work_branch:
        return
    exists = _git_run(["show-ref", "--verify", "--quiet", f"refs/heads/{work_branch}"], cwd=cwd)
    cmd = ["checkout", "-q"]
    if exists.returncode != 0:
        cmd.append("-b")
    cmd.append(work_branch)
    _git_run(cmd, cwd=cwd, check=True)


def create_swarm_worktree(repo_cwd: str, work_branch: str, project: str, instance: str = "") -> tuple[str, str]:
    """Provision or reuse an isolated git worktree for a Swarm worker branch."""
    if not work_branch:
        raise ValueError("--worktree requires a non-empty --work-branch")
    if work_branch in PROTECTED_BRANCHES:
        raise ValueError(f"Refusing protected branch as --work-branch: {work_branch}")
    repo_root = _git_run(["rev-parse", "--show-toplevel"], cwd=repo_cwd, check=True).stdout.strip()
    base_sym = _git_run(["symbolic-ref", "--short", "HEAD"], cwd=repo_root)
    base_ref = base_sym.stdout.strip() if base_sym.returncode == 0 and base_sym.stdout.strip() else _git_run(["rev-parse", "HEAD"], cwd=repo_root, check=True).stdout.strip()

    wt_path = preview_worktree_path(project, work_branch)
    if wt_path.exists():
        cur_proc = _git_run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=str(wt_path))
        cur_branch = cur_proc.stdout.strip() if cur_proc.returncode == 0 else ""
        if cur_branch != work_branch:
            raise ValueError(f"Worktree path {wt_path} already exists on branch '{cur_branch}', expected '{work_branch}'")
        record_tracked_worktree(repo_root, str(wt_path), work_branch, project, instance=instance, base_ref=base_ref)
        return str(wt_path), base_ref

    wt_path.parent.mkdir(parents=True, exist_ok=True)
    exists = _git_run(["show-ref", "--verify", "--quiet", f"refs/heads/{work_branch}"], cwd=repo_root)
    add_cmd = ["worktree", "add"]
    if exists.returncode == 0:
        add_cmd.extend([str(wt_path), work_branch])
    else:
        add_cmd.extend(["-b", work_branch, str(wt_path), "HEAD"])
    proc = _git_run(add_cmd, cwd=repo_root, timeout=20.0)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Failed to create worktree at {wt_path}")
    record_tracked_worktree(repo_root, str(wt_path), work_branch, project, instance=instance, base_ref=base_ref)
    return str(wt_path), base_ref


def _is_branch_merged(repo_root: str, branch: str, base_ref: str) -> bool:
    """Return True if branch does not exist anymore or its tip is reachable from HEAD or base_ref."""
    ref = f"refs/heads/{branch}"
    if _git_run(["show-ref", "--verify", "--quiet", ref], cwd=repo_root).returncode != 0:
        return True
    targets = ["HEAD"]
    if base_ref and base_ref not in targets:
        targets.append(base_ref)
    for target in targets:
        if _git_run(["merge-base", "--is-ancestor", ref, target], cwd=repo_root).returncode == 0:
            return True
    return False


def cleanup_worktree(wt_path: str, force: bool = False) -> dict[str, Any]:
    """Safely remove a tracked Swarm worktree once clean and merged (unless force=True)."""
    tracked = load_tracked_worktrees()
    meta = tracked.get(str(wt_path)) or {}
    repo_root = meta.get("repo", "")
    branch = meta.get("branch", "")
    base_ref = meta.get("base_ref", "")
    p = Path(wt_path)

    if not p.exists():
        if repo_root and os.path.isdir(repo_root):
            _git_run(["worktree", "prune"], cwd=repo_root)
        _remove_tracked_worktree(wt_path)
        return {"path": str(wt_path), "branch": branch, "status": "pruned_missing"}

    if not repo_root or not os.path.isdir(repo_root):
        top = _git_run(["rev-parse", "--git-common-dir"], cwd=str(p))
        if top.returncode == 0 and top.stdout.strip():
            repo_root = str(Path(os.path.abspath(os.path.join(str(p), top.stdout.strip()))).parent)

    if not force:
        st = _git_run(["status", "--porcelain"], cwd=str(p))
        if st.returncode != 0 or st.stdout.strip():
            return {"path": str(wt_path), "branch": branch, "status": "skipped_dirty"}
        if repo_root and branch and not _is_branch_merged(repo_root, branch, base_ref):
            return {"path": str(wt_path), "branch": branch, "status": "skipped_unmerged"}

    rm_args = ["worktree", "remove"]
    if force:
        rm_args.append("--force")
    rm_args.append(str(p))
    if repo_root and os.path.isdir(repo_root):
        res = _git_run(rm_args, cwd=repo_root, timeout=20.0)
        if res.returncode != 0:
            return {
                "path": str(wt_path),
                "branch": branch,
                "status": "error",
                "detail": (res.stderr or res.stdout).strip(),
            }
        _git_run(["worktree", "prune"], cwd=repo_root)
    else:
        return {"path": str(wt_path), "branch": branch, "status": "error", "detail": "repository root not found"}

    _remove_tracked_worktree(wt_path)
    return {"path": str(wt_path), "branch": branch, "status": "removed"}


def cleanup_all_tracked_worktrees(force: bool = False, project: str = "") -> list[dict[str, Any]]:
    """Safely clean up all tracked Swarm worktrees (or those matching project)."""
    results: list[dict[str, Any]] = []
    for wt_path, meta in list(load_tracked_worktrees().items()):
        if project and (meta or {}).get("project") != project:
            continue
        results.append(cleanup_worktree(wt_path, force=force))
    return results


def _is_guard_bin_file(path_str: str, guard_dir: str) -> bool:
    """Return True if path_str points inside any guard-bin wrapper directory."""
    if not path_str:
        return False
    p = Path(os.path.abspath(os.path.expanduser(path_str)))
    return p.parent.name == "guard-bin" or os.path.realpath(p.parent) == os.path.realpath(guard_dir)


def find_real_binary(name: str, env_override: str, guard_dir: str) -> str:
    """Resolve the real executable for name, skipping any guard-bin wrapper directories."""
    override_val = os.environ.get(env_override, "").strip()
    if override_val and os.path.isfile(override_val) and os.access(override_val, os.X_OK) and not _is_guard_bin_file(override_val, guard_dir):
        return override_val

    guard_real = os.path.realpath(guard_dir)
    search_dirs: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep) + [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.path.expanduser("~/.local/bin"),
        "/usr/bin",
        "/bin",
    ]:
        if not entry:
            continue
        if Path(entry).name == "guard-bin" or os.path.realpath(entry) == guard_real:
            continue
        if entry not in search_dirs:
            search_dirs.append(entry)

    clean_path = os.pathsep.join(search_dirs)
    found = shutil.which(name, path=clean_path)
    return found or ""


def wrap_guarded_env(
    role: str,
    repo_mode: str,
    extra_env: dict[str, str],
    argv: list[str],
    auto_close_tab: bool = False,
) -> list[str]:
    """Wrap command with guard-bin PATH and role policy env vars."""
    guard_dir = str(ROOT_DIR / "bin" / "guard-bin")
    real_git = find_real_binary("git", "HERDR_REAL_GIT", guard_dir) or "/usr/bin/git"
    real_gh = find_real_binary("gh", "HERDR_REAL_GH", guard_dir)
    real_glab = find_real_binary("glab", "HERDR_REAL_GLAB", guard_dir)
    real_sleep = find_real_binary("sleep", "HERDR_REAL_SLEEP", guard_dir) or "/bin/sleep"
    bin_dir = str(ROOT_DIR / "bin")

    guard_real = os.path.realpath(guard_dir)
    path_parts: list[str] = [guard_dir, bin_dir]
    for entry in (
        ["/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")]
        + os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep)
    ):
        if not entry:
            continue
        if os.path.realpath(entry) == guard_real or Path(entry).name == "guard-bin":
            continue
        if entry not in path_parts:
            path_parts.append(entry)
    new_path = os.pathsep.join(path_parts)

    transport = resolve_transport(cfg=None)
    env_pairs = {
        "HERDR_ENV": "1",
        "HERDR_AGENT_ROLE": role,
        "HERDR_REPO_MODE": repo_mode,
        "HERDR_REAL_GIT": real_git,
        "HERDR_REAL_GH": real_gh,
        "HERDR_REAL_GLAB": real_glab,
        "HERDR_REAL_SLEEP": real_sleep,
        "HERDR_APP_BIN": herdr_app_bin(),
        "HC_BIN": hc_bin(),
        "HERDR_BIN_PATH": herdr_tui_bin(),
        "HERDR_TEAM_TRANSPORT": str(extra_env.get("HERDR_TEAM_TRANSPORT") or transport),
        "HERDR_GUARD_TIMEOUT": str(os.environ.get("HERDR_GUARD_TIMEOUT") or "60"),
        "HERDR_GUARD_DEPTH": "0",
        "PATH": new_path,
    }
    env_pairs.update(extra_env)
    inner = [str(ROOT_DIR / "bin" / "hteam-run-pane"), *argv] if auto_close_tab else argv
    cmd = ["env"] + [f"{k}={v}" for k, v in env_pairs.items()] + inner
    return cmd


def _stdin_is_tty() -> bool:
    """True only when raw keystrokes can be read (a real terminal, not a pipe)."""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:
        return False


def back_key() -> str:
    """Label of the 'go back' key for this terminal."""
    return "Esc" if _stdin_is_tty() else "b"


def back_hint() -> str:
    """Inline hint such as 'Esc=back' (or 'b=back' where Esc cannot be read)."""
    return f"{back_key()}=back"


def _clean_input(raw: str) -> str:
    cleaned = raw.replace("\ufffd", "")
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    return cleaned.strip()


def safe_input(prompt: str = "") -> str:
    """Read terminal input safely even if stray/partial non-UTF-8 bytes exist in stdin."""
    for io_stream in (sys.stdin, sys.stdout):
        if hasattr(io_stream, "reconfigure"):
            try:
                io_stream.reconfigure(errors="replace")
            except Exception:
                pass
    return _clean_input(input(prompt))


def read_input(prompt: str = "", allow_esc_back: bool = False) -> str:
    """Read one line of terminal input.

    With allow_esc_back on a real TTY, a bare Esc returns "b" (go back) at once,
    without waiting for Enter. Arrow keys and other escape sequences are
    swallowed so they never land in the answer. Non-TTY stdin (pipes, CI,
    tests) falls back to plain line input, where "b" still means back.
    """
    if not allow_esc_back or not _stdin_is_tty():
        return safe_input(prompt)

    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    buf: list[str] = []
    try:
        tty.setcbreak(fd)
        sys.stdout.write(prompt)
        sys.stdout.flush()
        while True:
            first = os.read(fd, 1)
            if not first:
                raise EOFError
            byte = first[0]
            if first in (b"\r", b"\n"):
                break
            if first == b"\x03":
                raise KeyboardInterrupt
            if first == b"\x04":
                raise EOFError
            if first in (b"\x7f", b"\x08"):
                if buf:
                    buf.pop()
                    sys.stdout.write("\b \b")
                    sys.stdout.flush()
                continue
            if first == b"\x15":  # Ctrl-U clears the line
                while buf:
                    buf.pop()
                    sys.stdout.write("\b \b")
                sys.stdout.flush()
                continue
            if first == b"\x1b":
                # Bare Esc = back. Esc followed by '[' / 'O' is an arrow/Home/PgUp
                # sequence: swallow it and keep editing instead of going back.
                if not select.select([fd], [], [], 0.06)[0]:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    return "b"
                follow = os.read(fd, 1)
                if follow not in (b"[", b"O"):
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    return "b"
                for _ in range(5):
                    if not select.select([fd], [], [], 0.02)[0]:
                        break
                    nxt = os.read(fd, 1)
                    if nxt and 0x40 <= nxt[0] <= 0x7E:
                        break
                continue
            if byte < 32:
                continue  # other control keys are ignored, never stored
            width = 1
            if byte >> 5 == 0b110:
                width = 2
            elif byte >> 4 == 0b1110:
                width = 3
            elif byte >> 3 == 0b11110:
                width = 4
            raw = first if width == 1 else first + os.read(fd, width - 1)
            text = raw.decode("utf-8", "replace")
            buf.append(text)
            sys.stdout.write(text)
            sys.stdout.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    sys.stdout.write("\n")
    sys.stdout.flush()
    return _clean_input("".join(buf))


def interactive_pick_model(
    runtime: str,
    cfg: dict[str, Any] | None = None,
    default_model: str = "",
    allow_back: bool = False,
) -> str | None:
    """Show numbered list of discovered models for runtime and let user pick by number or Enter."""
    cfg = cfg or {}
    raw_models = discover_models(runtime, cfg)
    allowed_models = [m for m in raw_models if not is_model_blocked(m, cfg)]
    blocked_models = [m for m in raw_models if is_model_blocked(m, cfg)]

    shown_models = list(allowed_models)
    while True:
        print(f"\nAvailable models for {runtime} ({len(shown_models)}):")
        print(f"  [0] (CLI default){' (default)' if not default_model else ''}")
        for idx, m in enumerate(shown_models, start=1):
            mark = " (default)" if m == default_model else ""
            print(f"  [{idx}] {m}{mark}")
        if blocked_models:
            print(f"  ({len(blocked_models)} blocked models hidden)")
        if allow_back:
            print(f"  [{back_key()}] Back")

        hint = f"[0, number, /filter, or {back_hint()}]" if allow_back else "[0, number, or /filter]"
        raw = read_input(f"Select model for {runtime} {hint}: ", allow_esc_back=allow_back)
        if allow_back and raw.lower() in ("b", "back"):
            return None
        if not raw:
            return default_model
        if raw == "0":
            return ""
        if raw.startswith("/"):
            kw = raw[1:].strip().lower()
            shown_models = [m for m in allowed_models if kw in m.lower()] if kw else list(allowed_models)
            continue
        if raw.isdigit() and 1 <= int(raw) <= len(shown_models):
            return shown_models[int(raw) - 1]
        if raw.isdigit():
            print("Invalid number, try again.")
            continue
        reason = is_model_blocked(raw, cfg)
        if reason:
            print("Model '{}' is locked/blocked ({}), choose another.".format(raw, reason))
            continue
        return raw


def interactive_pick_runtime(
    title: str,
    default_rt: str,
    allow_ask: bool = False,
    available: dict[str, str | None] | None = None,
    cfg: dict[str, Any] | None = None,
    default_model: str = "",
    allow_back: bool = False,
) -> tuple[str, str] | None:
    """Prompt user cleanly in terminal for runtime and numbered model choice."""
    available = available or probe_runtimes()
    options: list[str] = list(SUPPORTED_RUNTIMES)
    while True:
        print(f"\n=== {title} ===")
        for idx, rt in enumerate(options, start=1):
            status = "ready" if available.get(rt) else "not found"
            mark = " (default)" if rt == default_rt else ""
            print(f"  [{idx}] {rt:<9} [{status}]{mark}")
        if allow_ask:
            mark = " (default)" if default_rt == "ask" else ""
            print(f"  [a] ask       [prompt every time]{mark}")
        if allow_back:
            print(f"  [{back_key()}] Back (cancel)")

        hint = f"[{default_rt}, {back_hint()}]" if allow_back else f"[{default_rt}]"
        raw = read_input(f"Select runtime {hint}: ", allow_esc_back=allow_back).lower()
        if allow_back and raw in ("b", "back"):
            return None
        if not raw:
            chosen = default_rt if default_rt != "ask" or allow_ask else ""
            if not chosen:
                ready = [r for r in SUPPORTED_RUNTIMES if available.get(r)]
                chosen = ready[0] if ready else SUPPORTED_RUNTIMES[0]
        elif allow_ask and raw in ("a", "ask"):
            return "ask", ""
        elif raw.isdigit() and 1 <= int(raw) <= len(options):
            chosen = options[int(raw) - 1]
        elif raw in options:
            chosen = raw
        else:
            print("Invalid choice, try again.")
            continue

        if chosen == "ask":
            return "ask", ""
        model = interactive_pick_model(chosen, cfg=cfg, default_model=default_model, allow_back=allow_back)
        if model is None:
            continue
        return chosen, model


def format_cmd_preview(argv: list[str]) -> str:
    return " ".join(shlex.quote(x) for x in argv)


def resolve_decision_api_key(dm_cfg: dict[str, Any], provider: str) -> str:
    """Resolve API key from inline config, custom api_key_env, or provider default env vars."""
    inline = str(dm_cfg.get("api_key") or "").strip()
    if inline:
        return inline
    custom_env = str(dm_cfg.get("api_key_env") or "").strip()
    if custom_env and os.environ.get(custom_env, "").strip():
        return os.environ[custom_env].strip()
    for env_name in (DECISION_PROVIDERS.get(provider) or {}).get("env_vars", []):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


def discover_opencode_zen_models(
    cfg: dict[str, Any] | None = None,
    timeout: float = 3.0,
    provider: str = "opencode",
) -> list[str]:
    """Fetch live model list from OpenCode Console or Go `/v1/models`, falling back to local CLI."""
    import urllib.request

    out: list[str] = []
    prov_key = "opencode-go" if provider == "opencode-go" else "opencode"
    spec = DECISION_PROVIDERS[prov_key]

    def add(mid: str) -> None:
        val = mid.strip()
        for prefix in ("opencode-go/", "opencode/"):
            if val.startswith(prefix):
                val = val[len(prefix) :]
        if val and val not in out:
            out.append(val)

    dm = (cfg or {}).get("decision_model") or {}
    for m in spec["models"]:
        add(m)

    api_key = resolve_decision_api_key(dm, prov_key)
    headers = {
        "Accept": "application/json",
        "User-Agent": "herdr-agent-team/0.1",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        req = urllib.request.Request(spec["models_url"], headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("data") if isinstance(data, dict) else data
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id"):
                    add(str(item["id"]))
                elif isinstance(item, str):
                    add(item)
    except Exception:
        pass

    for m in discover_models("opencode", cfg):
        add(m)
    return out


def _resolve_opencode_target(model: str, custom_endpoint: str, is_go: bool = False) -> tuple[str, str, str]:
    """Return (protocol, endpoint, bare_model) for OpenCode Console or OpenCode Go models."""
    ep = custom_endpoint.strip()
    if ep.lower() == "auto":
        ep = ""
    go_mode = is_go or model.startswith("opencode-go/") or "/zen/go/" in ep
    bare = model
    for prefix in ("opencode-go/", "opencode/"):
        if bare.startswith(prefix):
            bare = bare[len(prefix) :]
            break
    low = bare.lower()

    base = "https://opencode.ai/zen/go/v1" if go_mode else "https://opencode.ai/zen/v1"
    sysone_ep = "https://opencode.ai/zen/go/v1/systemone" if go_mode else "https://opencode.ai/inference/systemone/v1/systemone"

    if ep.endswith("/systemone") or "decision" in low or low.startswith(("jev", "subq-snap")):
        return "systemone", ep or sysone_ep, bare
    if ep.endswith("/messages") or low.startswith(("claude-", "anthropic/", "qwen", "minimax")):
        return "anthropic_messages", ep or f"{base}/messages", bare
    return "openai_chat", ep or f"{base}/chat/completions", bare


def _build_decision_request(protocol: str, model: str, task_text: str) -> dict[str, Any]:
    """Build protocol-specific JSON payload for classifying a task into explore/fix/review/implement."""
    instructions = "Select the smallest safe project mode for the Human's task."
    if protocol == "openai_decisions":
        return {
            "model": model,
            "input": task_text,
            "questions": [
                {
                    "type": "choice",
                    "name": "mode",
                    "instructions": instructions,
                    "choices": [{"value": m, "description": desc} for m, desc in MODE_CRITERIA.items()],
                }
            ],
        }
    if protocol == "gemini_decisions":
        return {
            "model": model,
            "input": task_text,
            "questions": {
                "mode": {
                    "type": "choice",
                    "instructions": instructions,
                    "criteria": MODE_CRITERIA,
                }
            },
        }
    if protocol == "systemone":
        return {
            "model": model,
            "state": task_text,
            "questions": {
                "mode": {
                    "type": "choice",
                    "instructions": instructions,
                    "criteria": MODE_CRITERIA,
                }
            },
        }
    criteria_lines = "\n".join(f"- {k}: {v}" for k, v in MODE_CRITERIA.items())
    system_msg = (
        "Classify the user task into exactly one mode. "
        'Reply ONLY with JSON: {"mode":"explore|quick|fix|implement","confidence":0.0-1.0}.\n'
        f"{criteria_lines}"
    )
    if protocol == "anthropic_messages":
        return {
            "model": model,
            "max_tokens": 128,
            "temperature": 0,
            "system": system_msg,
            "messages": [{"role": "user", "content": task_text}],
        }
    if protocol == "openai_chat":
        return {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": task_text},
            ],
        }
    raise ValueError(f"Unsupported decision protocol: {protocol}")


def _extract_mode_from_text(content: str) -> tuple[str, float]:
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if match:
        parsed = json.loads(match.group(0))
        return str(parsed.get("mode") or "").strip().lower(), float(parsed.get("confidence", 0.9))
    tok = content.strip().strip("\"'").lower()
    if tok in WORKFLOW_MODES:
        return tok, 0.85
    return "", 0.0


def _parse_decision_response(protocol: str, data: dict[str, Any]) -> tuple[str, float]:
    """Extract (mode, confidence) from protocol decision API response."""
    if protocol == "openai_decisions":
        answers = data.get("answers") or []
        ans = answers[0] if isinstance(answers, list) and answers else {}
        choice = str(ans.get("choice") or ans.get("value") or "").strip().lower()
        conf = float(ans.get("confidence", 1.0))
        return choice, conf

    if protocol in ("gemini_decisions", "systemone"):
        ans = (data.get("answers") or {}).get("mode") or {}
        choice = str(ans.get("choice") or "").strip().lower()
        conf = float(ans.get("confidence", (ans.get("probabilities") or {}).get(choice, 1.0)))
        return choice, conf

    if protocol == "anthropic_messages":
        blocks = data.get("content") or []
        text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
        return _extract_mode_from_text(text)

    if protocol == "openai_chat":
        choices = data.get("choices") or []
        if choices:
            content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
            return _extract_mode_from_text(content)
    return "", 0.0


def _format_http_error(exc: Any) -> str:
    """Extract informative JSON or text message from urllib HTTPError."""
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        body = ""
    if body:
        try:
            parsed = json.loads(body)
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict) and err.get("message"):
                return f"HTTP {exc.code}: {err['message']}"
            if isinstance(parsed, dict) and parsed.get("message"):
                return f"HTTP {exc.code}: {parsed['message']}"
        except Exception:
            pass
        return f"HTTP {exc.code}: {body[:200]}"
    return f"HTTP {exc.code}: {exc.reason}"


def decide_project_mode(
    task_text: str,
    cfg: dict[str, Any],
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Classify task_text into explore/fix/review/implement using configured decision model with safe fallback."""
    import urllib.error
    import urllib.request

    dm = cfg.get("decision_model") or {}
    provider = str(dm.get("provider") or "none").strip().lower()
    fallback_mode = normalize_workflow_mode(str(dm.get("fallback_mode") or "fix"), allow_auto=False)
    threshold = float(dm.get("confidence_threshold") or 0.65)

    def fallback(reason: str, confidence: float = 0.0) -> dict[str, Any]:
        return {
            "mode": fallback_mode,
            "confidence": confidence,
            "provider": provider,
            "model": str(dm.get("model") or ""),
            "fallback": True,
            "reason": reason,
        }

    if provider in ("", "none"):
        return fallback("decision_model provider is not configured")
    if provider not in DECISION_PROVIDERS:
        return fallback(f"unsupported decision provider: {provider}")

    spec = DECISION_PROVIDERS[provider]
    model = str(dm.get("model") or spec["default_model"]).strip()
    custom_endpoint = str(dm.get("endpoint") or "").strip()
    api_key = resolve_decision_api_key(dm, provider)

    if provider in ("opencode", "opencode-go"):
        protocol, endpoint, wire_model = _resolve_opencode_target(
            model, custom_endpoint, is_go=(provider == "opencode-go")
        )
    else:
        wire_model = model
        endpoint = custom_endpoint or spec["endpoint"]
        protocol = {
            "openai": "openai_decisions",
            "gemini": "gemini_decisions",
            "jev": "systemone",
            "subq": "systemone",
        }[provider]

    if not api_key and not (provider == "opencode" and protocol == "openai_chat" and wire_model.endswith("-free")):
        envs = ", ".join(spec["env_vars"])
        return fallback(f"missing API key (set {envs} or configure via `ht config`)")

    payload = _build_decision_request(protocol, wire_model, task_text)
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "herdr-agent-team/0.1",
    }
    if provider in ("opencode", "opencode-go") or "/zen/go/" in endpoint:
        headers["x-opencode-session"] = f"ht-decide-{uuid.uuid4().hex[:12]}"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        if protocol == "anthropic_messages":
            headers["x-api-key"] = api_key
            headers["anthropic-version"] = "2023-06-01"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        mode, confidence = _parse_decision_response(protocol, data)
    except urllib.error.HTTPError as exc:
        return fallback(f"request error: {_format_http_error(exc)}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        return fallback(f"request error: {exc}")

    mode = MODE_ALIASES.get(mode, mode)
    if mode not in WORKFLOW_MODES:
        return fallback(f"unrecognized mode '{mode}' from {provider}", confidence)
    if confidence < threshold:
        return fallback(f"confidence {confidence:.2f} < threshold {threshold:.2f}", confidence)

    return {
        "mode": mode,
        "confidence": confidence,
        "provider": provider,
        "protocol": protocol,
        "endpoint": endpoint,
        "model": wire_model,
        "fallback": False,
        "reason": "decision_model",
    }
