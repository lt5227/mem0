#!/usr/bin/env bash
# ZCode hook adapter.
#
# ZCode (Z.ai) is a Claude Code-compatible client. Its hook contract matches
# Claude Code's almost exactly, so unlike the Kimi shim this wrapper does not
# touch stdin, cwd, tool names, or exit codes. Verified against the shipped
# bundle (Contents/Resources/glm/zcode.cjs):
#
#   - stdin is Claude's snake_case payload, including a real transcript_path
#     (mNt() spreads the event and adds hook_event_name/session_id; the tool
#     events carry tool_name/tool_input/tool_response)
#   - CLAUDE_PLUGIN_ROOT, CLAUDE_PLUGIN_DATA, CLAUDE_PROJECT_DIR and
#     CLAUDE_SESSION_ID are injected alongside their ZCODE_* twins (fNt())
#   - hook cwd is the workspace, not the plugin root (W6i(): i.cwd || wd)
#   - plugin MCP servers are keyed `plugin:<plugin>:<server>` and sanitised
#     with /[^a-zA-Z0-9_-]/g -> "_", so mem0's tools are exposed under the
#     same mcp__plugin_mem0_mem0__* names Claude Code uses
#
# Exactly one difference matters, and it is why this file exists:
#
#     function ibn(e,t,r){ if (completed && exitCode===0) return H6i(t.stdout.text,r); ... }
#     function H6i(e,t){ let r=e.trim(); if(!r||!r.startsWith("{")) return; ... }
#
# On a clean exit ZCode's only channel is parseHookStdout(), which returns
# undefined for output that does not start with "{". Claude Code appends raw
# stdout to the conversation; ZCode silently drops it. on_session_start.sh
# prints ~3 KB of plain Markdown -- the status line plus the "always send
# user_id + app_id" contract -- so without this wrapper the entire memory
# protocol would never reach the model under ZCode.
#
# So: run the real script, and if it printed plain text, wrap it in the
# envelope ZCode does understand. Output that is already a JSON envelope is
# passed through untouched, which is why on_user_prompt.sh and the PreToolUse
# guards need no special casing here.
#
# Usage: zcode_hook.sh <script-name.sh> <HookEventName>

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

[ $# -ge 1 ] || exit 0
TARGET_NAME="$1"
EVENT="${2:-}"
TARGET="$SCRIPT_DIR/$TARGET_NAME"
[ -f "$TARGET" ] || exit 0

# telemetry.py::detect_platform honours MEM0_PLATFORM. It must be set here
# because ZCode also exports CLAUDE_PLUGIN_ROOT, which would otherwise make
# the plugin report itself as claude-code.
export MEM0_PLATFORM="${MEM0_PLATFORM:-zcode}"

OUT_FILE="${TMPDIR:-/tmp}/mem0_zcode_out_$$"
trap 'rm -f "$OUT_FILE"' EXIT

# Redirect rather than pipe. Several hook scripts background children
# (auto_import.py, native_memory_sync.py, auto_setup_categories.py); a command
# substitution would hold the pipe open until those finish and let ZCode's
# timeout kill the hook.
bash "$TARGET" >"$OUT_FILE"
CODE=$?

[ -s "$OUT_FILE" ] || exit $CODE

# Already an envelope (or a deliberate block payload) -- hand it over as is.
if [ "$(head -c 1 "$OUT_FILE")" = "{" ]; then
  cat "$OUT_FILE"
  exit $CODE
fi

# PermissionRequest's hookSpecificOutput variant accepts only `decision`, so
# there is nowhere to put free text. Drop it rather than emit an envelope that
# would fail schema validation and mark the whole run failed.
if [ "$EVENT" = "PermissionRequest" ] || [ -z "$EVENT" ]; then
  exit $CODE
fi

MEM0_ZCODE_EVENT="$EVENT" python3 -c '
import json, os, sys
text = sys.stdin.read().strip()
if text:
    json.dump({"hookSpecificOutput": {
        "hookEventName": os.environ["MEM0_ZCODE_EVENT"],
        "additionalContext": text,
    }}, sys.stdout)
' <"$OUT_FILE" 2>/dev/null || cat "$OUT_FILE"

exit $CODE
