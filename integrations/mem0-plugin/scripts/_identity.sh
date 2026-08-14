# Source this file. Sets MEM0_API_KEY, MEM0_RESOLVED_USER_ID, and settings.
#
# API key resolution (first non-empty wins):
#   1. MEM0_API_KEY env var (explicit / shell profile)
#   2. CLAUDE_PLUGIN_OPTION_API_KEY (injected by Claude Code userConfig)
#   3. CLAUDE_PLUGIN_OPTION_MEM0_API_KEY (legacy userConfig)
#   4. Extract from shell profile files (~/.zshrc, ~/.bashrc, etc.)
#      Desktop app doesn't inherit shell env — this fallback covers users
#      who set MEM0_API_KEY in their profile but use the Desktop app.
#
# Settings: ~/.mem0/settings.json (user-editable, falls back to defaults)

_SCRIPT_DIR="$( cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd )"

# Resolve API key: env var > userConfig > shell profile extraction
if [ -z "${MEM0_API_KEY:-}" ] && [ -n "${CLAUDE_PLUGIN_OPTION_API_KEY:-}" ]; then
  MEM0_API_KEY="$CLAUDE_PLUGIN_OPTION_API_KEY"
  export MEM0_API_KEY
fi
if [ -z "${MEM0_API_KEY:-}" ] && [ -n "${CLAUDE_PLUGIN_OPTION_MEM0_API_KEY:-}" ]; then
  MEM0_API_KEY="$CLAUDE_PLUGIN_OPTION_MEM0_API_KEY"
  export MEM0_API_KEY
fi
# Fallback: extract MEM0_API_KEY from shell profile files.
# The Desktop app only reads PATH from shell profiles — env vars like
# MEM0_API_KEY are not inherited. This grep-based extraction handles
# the common `export MEM0_API_KEY=...` pattern without sourcing the
# full profile (which could have side effects).
if [ -z "${MEM0_API_KEY:-}" ]; then
  for _profile in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.zprofile" "$HOME/.bash_profile" "$HOME/.profile"; do
    if [ -f "$_profile" ]; then
      _extracted=$(grep -E '^\s*(export\s+)?MEM0_API_KEY=' "$_profile" 2>/dev/null \
        | tail -1 \
        | sed 's/^[^=]*=//' \
        | sed "s/^[\"']//;s/[\"']$//" \
        | sed 's/#.*//' \
        | tr -d '[:space:]')
      # Only use literal values — skip variable references like ${OTHER_VAR}
      if [ -n "$_extracted" ] && [ "${_extracted#\$}" = "$_extracted" ]; then
        MEM0_API_KEY="$_extracted"
        export MEM0_API_KEY
        break
      fi
    fi
  done
fi

_mem0_resolve_identity() {
  if [ -n "${MEM0_USER_ID:-}" ]; then
    printf '%s' "$MEM0_USER_ID"
    return
  fi
  if [ -n "${CLAUDE_PLUGIN_OPTION_USER_ID:-}" ]; then
    printf '%s' "$CLAUDE_PLUGIN_OPTION_USER_ID"
    return
  fi
  if [ -n "${_SETTINGS_USER_ID:-}" ]; then
    printf '%s' "$_SETTINGS_USER_ID"
    return
  fi
  printf '%s' "${USER:-default}"
}

# Load settings from ~/.mem0/settings.json
if command -v python3 >/dev/null 2>&1; then
  _SETTINGS_JSON=$(PYTHONPATH="$_SCRIPT_DIR" python3 -c "from load_settings import load_settings; import json; print(json.dumps(load_settings()))" 2>/dev/null || echo "{}")
  _SETTINGS_USER_ID=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('user_id',''))" 2>/dev/null || echo "")
  _SETTINGS_MODE=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('mode','platform'))" 2>/dev/null || echo "platform")
  _SETTINGS_API_URL=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('api_url',''))" 2>/dev/null || echo "")
  _SETTINGS_AUTO_SAVE=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(str(json.load(sys.stdin).get('auto_save',True)).lower())" 2>/dev/null || echo "true")
  _SETTINGS_AUTO_SEARCH=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(str(json.load(sys.stdin).get('auto_search',True)).lower())" 2>/dev/null || echo "true")
  _SETTINGS_SEARCH_LIMIT=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('search_limit',10))" 2>/dev/null || echo "10")
  _SETTINGS_RETENTION_SESSION_DAYS=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('retention_session_days',90))" 2>/dev/null || echo "90")
  _SETTINGS_CONFIDENCE_THRESHOLD=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('confidence_threshold',0.3))" 2>/dev/null || echo "0.3")
  _SETTINGS_GLOBAL_SEARCH=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(str(json.load(sys.stdin).get('global_search',False)).lower())" 2>/dev/null || echo "false")
  _SETTINGS_SENSITIVE_POLICY=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('sensitive_policy','reject'))" 2>/dev/null || echo "reject")
  _SETTINGS_DEBUG=$(echo "$_SETTINGS_JSON" | python3 -c "import sys,json; print(str(json.load(sys.stdin).get('debug',False)).lower())" 2>/dev/null || echo "false")
else
  _SETTINGS_USER_ID=""
  _SETTINGS_MODE="platform"
  _SETTINGS_API_URL=""
  _SETTINGS_AUTO_SAVE="true"
  _SETTINGS_AUTO_SEARCH="true"
  _SETTINGS_SEARCH_LIMIT="10"
  _SETTINGS_RETENTION_SESSION_DAYS="90"
  _SETTINGS_CONFIDENCE_THRESHOLD="0.3"
  _SETTINGS_GLOBAL_SEARCH="false"
  _SETTINGS_SENSITIVE_POLICY="reject"
  _SETTINGS_DEBUG="false"
fi

MEM0_MODE="${MEM0_MODE:-${CLAUDE_PLUGIN_OPTION_MODE:-$_SETTINGS_MODE}}"
MEM0_API_URL="${MEM0_API_URL:-${CLAUDE_PLUGIN_OPTION_API_URL:-$_SETTINGS_API_URL}}"
MEM0_SENSITIVE_POLICY="${MEM0_SENSITIVE_POLICY:-${CLAUDE_PLUGIN_OPTION_SENSITIVE_POLICY:-$_SETTINGS_SENSITIVE_POLICY}}"
MEM0_AUTO_SAVE="${MEM0_AUTO_SAVE:-$_SETTINGS_AUTO_SAVE}"
MEM0_AUTO_SEARCH="${MEM0_AUTO_SEARCH:-$_SETTINGS_AUTO_SEARCH}"
MEM0_SEARCH_LIMIT="${MEM0_SEARCH_LIMIT:-$_SETTINGS_SEARCH_LIMIT}"
MEM0_RETENTION_SESSION_DAYS="${MEM0_RETENTION_SESSION_DAYS:-$_SETTINGS_RETENTION_SESSION_DAYS}"
MEM0_CONFIDENCE_THRESHOLD="${MEM0_CONFIDENCE_THRESHOLD:-$_SETTINGS_CONFIDENCE_THRESHOLD}"
MEM0_GLOBAL_SEARCH="${MEM0_GLOBAL_SEARCH:-$_SETTINGS_GLOBAL_SEARCH}"
MEM0_DEBUG="${MEM0_DEBUG:-$_SETTINGS_DEBUG}"
case "$(printf '%s' "$MEM0_MODE" | tr '[:upper:]_' '[:lower:]-')" in
  self-hosted|selfhosted|local|oss) MEM0_MODE="self-hosted" ;;
  *) MEM0_MODE="platform" ;;
esac

MEM0_RESOLVED_USER_ID="$(_mem0_resolve_identity)"
export MEM0_RESOLVED_USER_ID

_MEM0_IDENTITY_ANNOTATION=""
if [ "$MEM0_RESOLVED_USER_ID" != "${USER:-default}" ]; then
  _MEM0_IDENTITY_ANNOTATION=" (override; default: ${USER:-default})"
fi

MEM0_CONNECTION_READY="false"
if [ "$MEM0_MODE" = "self-hosted" ] || [ -n "${MEM0_API_KEY:-}" ]; then
  MEM0_CONNECTION_READY="true"
fi

export _MEM0_IDENTITY_ANNOTATION MEM0_MODE MEM0_API_URL MEM0_CONNECTION_READY
export MEM0_AUTO_SAVE MEM0_AUTO_SEARCH MEM0_SEARCH_LIMIT MEM0_RETENTION_SESSION_DAYS MEM0_CONFIDENCE_THRESHOLD MEM0_GLOBAL_SEARCH MEM0_SENSITIVE_POLICY MEM0_DEBUG

# Also resolve project context
. "$_SCRIPT_DIR/_project.sh"
