#!/usr/bin/env bash
# Fail-closed loopback-only launcher for MIT 8beeeaaat/touchdesigner-mcp (pinned 2.3.0).
# Runs on macOS Apple Silicon (Bash 3.2 compatible) and Linux; refuses non-loopback targets.
set -euo pipefail

readonly TD_MCP_PKG="touchdesigner-mcp-server@2.3.0"
readonly DEFAULT_HOST="http://127.0.0.1"
readonly DEFAULT_PORT="9981"

fail_closed() {
  printf 'touchdesigner-sota-mcp REFUSED: %s\n' "$1" >&2
  exit 78
}

resolve_bin() {
  local name="$1"
  local candidate
  for candidate in \
    "${HOME}/.local/share/mise/shims/${name}" \
    "${HOME}/.local/bin/${name}" \
    "/opt/homebrew/bin/${name}" \
    "/usr/local/bin/${name}"; do
    if [[ -x "${candidate}" ]]; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  if command -v "${name}" >/dev/null 2>&1; then
    command -v "${name}"
    return 0
  fi
  return 1
}

# 1. Fail-closed loopback host & port validation
td_host="${TD_MCP_HOST:-${DEFAULT_HOST}}"
td_host_lower="$(printf '%s' "${td_host}" | tr '[:upper:]' '[:lower:]')"
case "${td_host_lower}" in
  "http://127.0.0.1"|"http://localhost") ;;
  *)
    fail_closed "TD_MCP_HOST must be http://127.0.0.1 or http://localhost (got: ${td_host})"
    ;;
esac

td_port="${TD_MCP_PORT:-${DEFAULT_PORT}}"
if ! [[ "${td_port}" =~ ^[0-9]+$ ]] || (( td_port < 1024 || td_port > 65535 )); then
  fail_closed "TD_MCP_PORT must be an unprivileged integer port 1024..65535 (got: ${td_port})"
fi

# 2. Refuse any caller-supplied CLI flags that attempt to override host/HTTP binding
if (( $# > 0 )); then
  fail_closed "unexpected CLI arguments; configure loopback port strictly via TD_MCP_PORT"
fi

# 3. Resolve ARM64/mise/Homebrew Node & npx and enforce upstream engines (^22.18 || ^24 || >=26)
NODE_BIN="$(resolve_bin node)" || fail_closed "node not found in mise/homebrew/PATH"
NPX_BIN="$(resolve_bin npx)" || fail_closed "npx not found in mise/homebrew/PATH"

node_ver_raw="$("${NODE_BIN}" -v 2>/dev/null || true)"
node_ver="${node_ver_raw#v}"
IFS='.' read -r node_major node_minor _ <<< "${node_ver}"
if ! [[ "${node_major:-}" =~ ^[0-9]+$ && "${node_minor:-}" =~ ^[0-9]+$ ]]; then
  fail_closed "unable to parse Node.js version from '${node_ver_raw}'"
fi

node_ok=0
if (( node_major == 22 && node_minor >= 18 )) || (( node_major == 24 )) || (( node_major >= 26 )); then
  node_ok=1
fi
if (( node_ok == 0 )); then
  fail_closed "Node.js ${node_ver_raw} unsupported by ${TD_MCP_PKG} (requires 22.18+, 24.x, or >=26; odd 23/25 unsupported)"
fi

# Ensure mise/homebrew Node comes first for npx child execution
node_dir="$(dirname "${NODE_BIN}")"
npx_dir="$(dirname "${NPX_BIN}")"
export PATH="${node_dir}:${npx_dir}:${PATH}"

exec "${NPX_BIN}" -y "${TD_MCP_PKG}" "--host=${td_host_lower}" "--port=${td_port}"
