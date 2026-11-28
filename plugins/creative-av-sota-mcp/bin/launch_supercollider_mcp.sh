#!/usr/bin/env bash
# Fail-closed loopback-only launcher for MIT Tok/SuperColliderMCP (PyPI supercollider-mcp==0.2.1).
# Streams timestamped OSC bundles strictly to local scsynth (127.0.0.1:57110). Bash 3.2 compatible.
set -euo pipefail

readonly SC_MCP_PKG="supercollider-mcp==0.2.1"
readonly DEFAULT_HOST="127.0.0.1"
readonly DEFAULT_PORT="57110"

fail_closed() {
  printf 'creative-av-sota-mcp (supercollider) REFUSED: %s\n' "$1" >&2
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

if (( $# > 0 )); then
  fail_closed "unexpected CLI arguments; configure loopback OSC target via SC_HOST/SC_PORT"
fi

sc_host="${SC_HOST:-${DEFAULT_HOST}}"
sc_host_lower="$(printf '%s' "${sc_host}" | tr '[:upper:]' '[:lower:]')"
case "${sc_host_lower}" in
  "127.0.0.1"|"localhost") ;;
  *)
    fail_closed "SC_HOST must be 127.0.0.1 or localhost (got: ${sc_host})"
    ;;
esac

sc_port="${SC_PORT:-${DEFAULT_PORT}}"
if ! [[ "${sc_port}" =~ ^[0-9]+$ ]] || (( sc_port < 1024 || sc_port > 65535 )); then
  fail_closed "SC_PORT must be an integer 1024..65535 (got: ${sc_port})"
fi

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found in mise/homebrew/PATH"
uvx_dir="$(dirname "${UVX_BIN}")"
export PATH="${uvx_dir}:${PATH}"
export SC_HOST="127.0.0.1"
export SC_PORT="${sc_port}"

exec "${UVX_BIN}" --from "${SC_MCP_PKG}" supercollider-mcp
