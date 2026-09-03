"""Validate the ZCode plugin manifests, hook wiring, and output adapter.

ZCode (Z.ai) is a Claude Code-compatible client, so most of the plugin is
reused verbatim. These tests lock down the handful of places where ZCode's
runtime genuinely differs and a stray edit would silently disable memory:

  - `${user_config.X}` without a manifest `default` throws at expansion time
    and ZCode drops the whole MCP server, so every reference needs a default
  - only seven hook events exist; PreCompact is not one of them
  - hook command templates expand a fixed variable whitelist
  - a clean-exit hook communicates *only* through JSON stdout, so plain text
    must be wrapped by zcode_hook.sh or it is discarded
"""

import json
import os
import re
import subprocess

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(os.path.dirname(PLUGIN_DIR))

MANIFEST = os.path.join(PLUGIN_DIR, ".zcode-plugin", "plugin.json")
HOOKS = os.path.join(PLUGIN_DIR, "hooks", "zcode-hooks.json")
LEGACY_CLAUDE_HOOKS = os.path.join(PLUGIN_DIR, "hooks", "hooks.json")
WRAPPER = os.path.join(PLUGIN_DIR, "scripts", "zcode_hook.sh")
# ZCode resolves a directory marketplace with the candidate list
# [".claude-plugin/marketplace.json", "marketplace.json"] -- a
# .zcode-plugin/marketplace.json is never consulted, so the Claude catalog is
# the one that has to stay valid for ZCode installs.
ROOT_MARKETPLACE = os.path.join(REPO_ROOT, ".claude-plugin", "marketplace.json")

# zcode.cjs: Jr = {SessionStart, UserPromptSubmit, PreToolUse, PermissionRequest,
#                  PostToolUse, PostToolUseFailure, Stop}
ZCODE_EVENTS = {
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest",
    "PostToolUse", "PostToolUseFailure", "Stop",
}

# zcode.cjs hEe(): the hook command/arg template whitelist.
HOOK_TEMPLATE_VARS = {
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "CLAUDE_SESSION_ID", "CLAUDE_SKILL_DIR",
    "ZCODE_PLUGIN_DATA", "ZCODE_PLUGIN_ROOT", "ZCODE_PROJECT_DIR",
    "ZCODE_SESSION_ID", "ZCODE_SKILL_DIR",
}
# hEe() throws for these two rather than expanding them.
HOOK_TEMPLATE_FORBIDDEN = {"CLAUDE_SKILL_DIR", "ZCODE_SKILL_DIR"}


def _load(path):
    with open(path) as fh:
        return json.load(fh)


def _hook_commands():
    for event, entries in _load(HOOKS)["hooks"].items():
        for entry in entries:
            for hook in entry["hooks"]:
                yield event, hook["command"]


def test_manifest_parses_and_has_required_fields():
    m = _load(MANIFEST)
    assert m["name"] == "mem0"
    assert re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", m["name"])
    for field in ("version", "description", "skills", "hooks", "mcpServers", "userConfig"):
        assert field in m, f"manifest missing {field}"


def test_every_user_config_reference_has_a_default():
    """`t.options[i] ?? t.userConfigDefaults[i]` throws when both are undefined,
    and the thrown expansion drops the entire MCP server."""
    m = _load(MANIFEST)
    env = m["mcpServers"]["mem0"]["env"]
    referenced = {k for v in env.values() for k in re.findall(r"\$\{user_config\.(\w+)\}", v)}
    assert referenced, "expected the MCP server to read user config"
    for key in referenced:
        assert key in m["userConfig"], f"${{user_config.{key}}} is not declared"
        assert "default" in m["userConfig"][key], (
            f"userConfig.{key} needs a default; without one ZCode drops the mem0 MCP server"
        )


def test_user_config_defaults_are_empty_so_shared_settings_win():
    """Empty defaults fall through to ~/.mem0/settings.json, which is the only
    configuration all three clients read -- that is what keeps ZCode, Claude
    Code, and Codex resolving the same user_id and backend."""
    m = _load(MANIFEST)
    for key in ("mode", "api_url", "user_id", "api_key", "sensitive_policy"):
        assert m["userConfig"][key]["default"] == "", (
            f"userConfig.{key} must default to empty or it overrides ~/.mem0/settings.json"
        )


def test_mcp_server_shape_is_valid_stdio():
    srv = _load(MANIFEST)["mcpServers"]["mem0"]
    assert srv["type"] == "stdio"
    assert isinstance(srv["command"], str)  # array commands crash Settings -> MCP
    assert isinstance(srv["args"], list)
    assert all(isinstance(a, str) for a in srv["args"])
    assert "url" not in srv  # exactly one of command/url may be present
    target = srv["args"][-1].replace("${ZCODE_PLUGIN_ROOT}", PLUGIN_DIR)
    assert os.path.isfile(target), f"MCP entrypoint missing: {target}"


def test_manifest_component_paths_resolve():
    m = _load(MANIFEST)
    assert os.path.isdir(os.path.join(PLUGIN_DIR, m["skills"]))
    assert os.path.isfile(os.path.join(PLUGIN_DIR, m["hooks"]))


def test_hook_events_are_supported_by_zcode():
    events = set(_load(HOOKS)["hooks"])
    unsupported = events - ZCODE_EVENTS
    assert not unsupported, f"ZCode has no such hook event(s): {sorted(unsupported)}"
    assert "PreCompact" not in events, (
        "PreCompact does not exist in ZCode; compaction is covered by SessionStart(compact)"
    )


def test_hook_templates_use_only_expandable_variables():
    for event, command in _hook_commands():
        for var in re.findall(r"\$\{([A-Z_]+)\}", command):
            assert var in HOOK_TEMPLATE_VARS, f"{event}: ${{{var}}} is not expanded by ZCode"
            assert var not in HOOK_TEMPLATE_FORBIDDEN, f"{event}: ${{{var}}} raises inside a hook"


def test_legacy_claude_hooks_are_noops_when_discovered_by_zcode(tmp_path):
    """ZCode also discovers Claude-compatible hooks/hooks.json.

    The dedicated ZCode manifest already registers hooks/zcode-hooks.json, so
    every legacy Claude hook must exit successfully before invoking its target
    whenever ZCODE_PLUGIN_ROOT is present.
    """
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "ZCODE_PLUGIN_ROOT": PLUGIN_DIR,
        "CLAUDE_PLUGIN_ROOT": str(tmp_path / "must-not-be-invoked"),
    }
    commands = [
        hook["command"]
        for entries in _load(LEGACY_CLAUDE_HOOKS)["hooks"].values()
        for entry in entries
        for hook in entry["hooks"]
    ]
    assert commands
    for command in commands:
        result = subprocess.run(
            ["bash", "-c", command],
            cwd=tmp_path,
            env=env,
            input="{}",
            capture_output=True,
            text=True,
            timeout=1,
        )
        assert result.returncode == 0, command
        assert not result.stdout
        assert not result.stderr


def test_wrapped_hooks_target_real_scripts_with_their_own_event():
    """zcode_hook.sh's second argument becomes hookSpecificOutput.hookEventName.
    ZCode discriminates the union on it, so a mismatch discards the output."""
    wrapped = 0
    for event, command in _hook_commands():
        if "zcode_hook.sh" not in command:
            continue
        wrapped += 1
        parts = command.split("zcode_hook.sh\"", 1)[1].split()
        script, declared_event = parts[0], parts[1]
        assert os.path.isfile(os.path.join(PLUGIN_DIR, "scripts", script)), f"missing {script}"
        assert declared_event == event, f"{script} declares {declared_event} under {event}"
    assert wrapped >= 6, "expected the lifecycle hooks to route through the wrapper"


def test_session_start_is_wrapped():
    """The one hook that must be wrapped: it prints plain Markdown, and ZCode's
    parseHookStdout() discards anything not starting with '{'."""
    commands = [c for e, c in _hook_commands() if e == "SessionStart"]
    assert any("zcode_hook.sh\" on_session_start.sh SessionStart" in c for c in commands)


def test_wrapper_is_executable():
    assert os.path.isfile(WRAPPER)
    assert os.access(WRAPPER, os.X_OK), "zcode_hook.sh must be executable"


def _run_wrapper(script_body, event):
    import tempfile
    scripts = os.path.join(PLUGIN_DIR, "scripts")
    fd, path = tempfile.mkstemp(suffix=".sh", dir=scripts)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(script_body)
        return subprocess.run(
            ["bash", WRAPPER, os.path.basename(path), event],
            input="{}", capture_output=True, text=True, timeout=30,
        )
    finally:
        os.unlink(path)


def test_wrapper_wraps_plain_text_into_an_envelope():
    r = _run_wrapper("#!/usr/bin/env bash\nprintf '## Mem0 Active\\n\\nuse app_id\\n'\n", "SessionStart")
    assert r.returncode == 0
    out = json.loads(r.stdout)
    assert set(out) == {"hookSpecificOutput"}
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "Mem0 Active" in out["hookSpecificOutput"]["additionalContext"]


def test_wrapper_passes_existing_json_through_untouched():
    envelope = '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"x"}}'
    r = _run_wrapper(f"#!/usr/bin/env bash\nprintf '%s' '{envelope}'\n", "UserPromptSubmit")
    assert json.loads(r.stdout) == json.loads(envelope)


def test_wrapper_emits_nothing_for_silent_hooks():
    r = _run_wrapper("#!/usr/bin/env bash\nexit 0\n", "Stop")
    assert r.stdout.strip() == ""


def test_wrapper_preserves_a_block_exit_code():
    r = _run_wrapper("#!/usr/bin/env bash\necho blocked >&2\nexit 2\n", "PreToolUse")
    assert r.returncode == 2, "exit 2 is ZCode's deny signal and must survive the wrapper"


def test_wrapper_does_not_wrap_permission_request():
    """PermissionRequest's union variant accepts only `decision`; an
    additionalContext envelope would fail validation and fail the run."""
    r = _run_wrapper("#!/usr/bin/env bash\nprintf 'plain text'\n", "PermissionRequest")
    assert r.stdout.strip() == ""


def test_root_marketplace_catalog_resolves_for_zcode():
    """The catalog ZCode reads when the repo is added as a directory
    marketplace. Its plugin `source` may be a plain relative string; ZCode
    passes it through and resolves it to a directory."""
    cat = _load(ROOT_MARKETPLACE)
    entry = next(p for p in cat["plugins"] if p["name"] == "mem0")
    source = entry["source"]
    path = source if isinstance(source, str) else source["path"]
    assert os.path.isdir(os.path.join(REPO_ROOT, path))
    # And that directory must carry a manifest ZCode recognises.
    assert any(
        os.path.isfile(os.path.join(REPO_ROOT, path, d, "plugin.json"))
        for d in (".zcode-plugin", ".claude-plugin", ".codex-plugin")
    )


# ---------------------------------------------------------------- cross-agent
# The point of the ZCode integration: one project's memory, readable from every
# client. That holds only if all three resolve the same (user_id, app_id).
#
# app_id comes from the git remote, so it is client-agnostic by construction.
# user_id and the backend are the parts a per-client config could pull apart,
# and the clients plumb configuration differently: Claude Code injects its
# userConfig as CLAUDE_PLUGIN_OPTION_*, Codex forwards the MEM0_* names listed
# in .codex-plugin/plugin.json, and ZCode expands ${user_config.*} into the MCP
# server's env. ZCode never sets CLAUDE_PLUGIN_OPTION_* at all (the string does
# not appear in its bundle), so the only configuration every client reads is
# ~/.mem0/settings.json -- which is why the ZCode manifest defaults its user
# config to empty rather than repeating "platform".

# A default install: the client is identified, but pins no memory settings.
CLIENT_ENVS = {
    "claude-code": {"CLAUDE_PLUGIN_ROOT": PLUGIN_DIR, "CLAUDECODE": "1"},
    "codex": {"PLUGIN_ROOT": PLUGIN_DIR},
    # Every ${user_config.*} expands to the manifest's empty default.
    "zcode": {
        "ZCODE_PLUGIN_ROOT": PLUGIN_DIR,
        "CLAUDE_PLUGIN_ROOT": PLUGIN_DIR,
        "MEM0_USER_ID": "",
        "MEM0_MODE": "",
        "MEM0_API_URL": "",
        "MEM0_API_KEY": "",
        "MEM0_SENSITIVE_POLICY": "",
    },
}

SHARED_SETTINGS = {
    "mode": "self-hosted",
    "api_url": "http://127.0.0.1:8888",
    "user_id": "shared-identity",
}

_PROBE = """
import json, sys
sys.path.insert(0, {scripts!r})
from _identity import resolve_user_id
from _project import resolve_project_id
from _backend import resolve_mode, resolve_api_url
from telemetry import detect_platform
print(json.dumps({{
    "user_id": resolve_user_id(),
    "app_id": resolve_project_id({repo!r}),
    "mode": resolve_mode(),
    "api_url": resolve_api_url(),
    "platform": detect_platform(),
}}))
"""


def _probe(client, home):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "USER": os.environ.get("USER", "default"),
    }
    env.update(CLIENT_ENVS[client])
    r = subprocess.run(
        ["python3", "-c", _PROBE.format(
            scripts=os.path.join(PLUGIN_DIR, "scripts"), repo=REPO_ROOT)],
        capture_output=True, text=True, env=env, cwd=REPO_ROOT, timeout=60,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _seed_shared_settings(home):
    """Write the one configuration file every client reads."""
    mem0_dir = home / ".mem0"
    mem0_dir.mkdir(parents=True, exist_ok=True)
    (mem0_dir / "settings.json").write_text(json.dumps(SHARED_SETTINGS))
    return home


def _probe_all(home):
    _seed_shared_settings(home)
    return {c: _probe(c, home) for c in CLIENT_ENVS}


def test_all_three_clients_resolve_the_same_memory_scope(_isolated_home):
    """(user_id, app_id) is the key memories are stored under. If the clients
    disagree here, they simply cannot read each other's memories."""
    results = _probe_all(_isolated_home)
    scopes = {c: (r["user_id"], r["app_id"]) for c, r in results.items()}
    assert len(set(scopes.values())) == 1, f"clients disagree on the memory scope: {scopes}"
    assert next(iter(scopes.values())) == ("shared-identity", "mem0ai-mem0")


def test_all_three_clients_resolve_the_same_backend(_isolated_home):
    """Same scope against different backends would still be two memory stores."""
    results = _probe_all(_isolated_home)
    backends = {c: (r["mode"], r["api_url"]) for c, r in results.items()}
    assert len(set(backends.values())) == 1, f"clients disagree on the backend: {backends}"
    assert next(iter(backends.values())) == ("self-hosted", "http://127.0.0.1:8888")


def test_zcode_empty_user_config_does_not_shadow_shared_settings(_isolated_home):
    """Regression guard for the manifest defaults. Had userConfig.mode defaulted
    to "platform" (as the Claude manifest does), ZCode would export
    MEM0_MODE=platform and silently read a different store than Claude Code."""
    result = _probe_all(_isolated_home)["zcode"]
    assert result["mode"] == "self-hosted"
    assert result["user_id"] == "shared-identity"


def test_each_client_is_identified_correctly(_isolated_home):
    """ZCode exports CLAUDE_PLUGIN_ROOT as an alias, so detection order matters:
    checking Claude Code first would label every ZCode session claude-code."""
    results = _probe_all(_isolated_home)
    assert {c: r["platform"] for c, r in results.items()} == {
        "claude-code": "claude-code", "codex": "codex", "zcode": "zcode",
    }


def test_app_id_is_the_git_remote_slug_not_a_client_path(_isolated_home):
    """A path-derived id differs per checkout; a remote-derived one is stable
    across machines and clients, which is what makes the memory portable."""
    assert _probe_all(_isolated_home)["zcode"]["app_id"] == "mem0ai-mem0"
