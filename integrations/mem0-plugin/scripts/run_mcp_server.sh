#!/usr/bin/env bash
set -euo pipefail

PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-${PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
PLUGIN_DATA="${CLAUDE_PLUGIN_DATA:-${PLUGIN_DATA:-$HOME/.mem0/plugin-data}}"

CLAUDE_PLUGIN_ROOT="$PLUGIN_ROOT" CLAUDE_PLUGIN_DATA="$PLUGIN_DATA" \
  "$PLUGIN_ROOT/scripts/ensure_deps.sh"

PYTHON="$PLUGIN_DATA/venv/bin/python3"
if [ ! -x "$PYTHON" ]; then
  echo "mem0 plugin: Python dependencies are unavailable; run $PLUGIN_ROOT/scripts/ensure_deps.sh" >&2
  exit 1
fi

exec "$PYTHON" "$PLUGIN_ROOT/scripts/mcp_server.py"
