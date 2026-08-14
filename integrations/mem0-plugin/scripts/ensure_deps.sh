#!/usr/bin/env bash
# Install plugin runtime dependencies into a persistent venv.
# The MCP Python SDK requires Python 3.10+, while macOS GUI apps may expose
# Apple's Python 3.9 as `python3`, so interpreter selection must be explicit.
set -euo pipefail

PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}"
DATA_DIR="${CLAUDE_PLUGIN_DATA:-${CODEX_PLUGIN_DATA:-${HOME}/.mem0/plugin-data}}"
VENV_DIR="${DATA_DIR}/venv"
REQ_SRC="${PLUGIN_ROOT}/requirements.txt"
REQ_STAMP="${DATA_DIR}/requirements.txt"
INSTALL_LOG="${DATA_DIR}/install.log"
FAILURE_MARKER="${DATA_DIR}/.install-failed"
LOCKDIR="${DATA_DIR}/.install-lock"

mkdir -p "${DATA_DIR}"

python_is_supported() {
  "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

select_python() {
  local candidate resolved
  local candidates=()
  if [ -n "${MEM0_PYTHON:-}" ]; then
    candidates+=("${MEM0_PYTHON}")
  fi
  candidates+=(
    python3.13
    python3.12
    python3.11
    python3.10
    python3
    /opt/homebrew/bin/python3
    /usr/local/bin/python3
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3
  )

  for candidate in "${candidates[@]}"; do
    if [[ "${candidate}" == */* ]]; then
      resolved="${candidate}"
      [ -x "${resolved}" ] || continue
    else
      resolved="$(command -v "${candidate}" 2>/dev/null || true)"
      [ -n "${resolved}" ] || continue
    fi
    if python_is_supported "${resolved}"; then
      printf '%s\n' "${resolved}"
      return 0
    fi
  done
  return 1
}

venv_is_ready() {
  [ -x "${VENV_DIR}/bin/python3" ] &&
    python_is_supported "${VENV_DIR}/bin/python3" &&
    "${VENV_DIR}/bin/python3" -c 'import httpx, mcp, mem0' >/dev/null 2>&1
}

mark_failure() {
  rm -f "${REQ_STAMP}"
  touch "${FAILURE_MARKER}"
}

needs_install=false
if ! venv_is_ready; then
  needs_install=true
elif ! diff -q "${REQ_SRC}" "${REQ_STAMP}" >/dev/null 2>&1; then
  needs_install=true
fi

if [ "${needs_install}" = "true" ]; then
  BOOTSTRAP_PYTHON="$(select_python || true)"
  if [ -z "${BOOTSTRAP_PYTHON}" ]; then
    mark_failure
    echo "mem0 plugin: Python 3.10 or newer is required; set MEM0_PYTHON to a compatible interpreter" >&2
    exit 1
  fi

  if mkdir "${LOCKDIR}" 2>/dev/null; then
    trap 'rmdir "${LOCKDIR}" 2>/dev/null || true' EXIT

    # --clear is required when an earlier GUI session created the venv with
    # Python 3.9. Guard the derived location before clearing anything.
    if [ -z "${DATA_DIR}" ] || [ "${DATA_DIR}" = "/" ] || [ "${VENV_DIR}" != "${DATA_DIR%/}/venv" ]; then
      mark_failure
      echo "mem0 plugin: refusing to recreate an unsafe venv path: ${VENV_DIR}" >&2
      exit 1
    fi

    : >"${INSTALL_LOG}"
    if ! "${BOOTSTRAP_PYTHON}" -m venv --clear "${VENV_DIR}" >>"${INSTALL_LOG}" 2>&1; then
      mark_failure
      echo "mem0 plugin: failed to create the Python environment; see ${INSTALL_LOG}" >&2
      exit 1
    fi

    "${VENV_DIR}/bin/pip" install --quiet --upgrade pip >>"${INSTALL_LOG}" 2>&1 || true
    if "${VENV_DIR}/bin/pip" install --quiet -r "${REQ_SRC}" >>"${INSTALL_LOG}" 2>&1 && venv_is_ready; then
      cp "${REQ_SRC}" "${REQ_STAMP}"
      rm -f "${FAILURE_MARKER}"
    else
      mark_failure
      echo "mem0 plugin: failed to install Python dependencies; see ${INSTALL_LOG}" >&2
      exit 1
    fi
  else
    # Another plugin process is installing. Wait for it, then validate the
    # resulting environment instead of assuming that it succeeded.
    for _ in $(seq 1 60); do
      [ ! -d "${LOCKDIR}" ] && break
      sleep 1
    done
    if ! venv_is_ready; then
      mark_failure
      echo "mem0 plugin: dependency installation failed in another session; see ${INSTALL_LOG}" >&2
      exit 1
    fi
  fi
fi
