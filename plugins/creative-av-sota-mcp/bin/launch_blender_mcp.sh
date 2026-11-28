#!/usr/bin/env bash
# Fail-closed loopback-only & ZERO-TELEMETRY launcher for MIT ahujasid/mcp-for-blender (PyPI 2.3.4).
# Enforces 127.0.0.1:9876 and mandatory DISABLE_TELEMETRY=true + BLENDER_MCP_DISABLE_TELEMETRY=true.
set -euo pipefail

readonly BLENDER_MCP_PKG="mcp-for-blender==2.3.4"
readonly DEFAULT_HOST="127.0.0.1"
readonly DEFAULT_PORT="9876"

fail_closed() {
  printf 'creative-av-sota-mcp (blender) REFUSED: %s\n' "$1" >&2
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

assert_telemetry_disabled() {
  local var_name="$1"
  local val="${2:-true}"
  local val_lower
  val_lower="$(printf '%s' "${val}" | tr '[:upper:]' '[:lower:]')"
  case "${val_lower}" in
    "true"|"1"|"yes"|"on") ;;
    *)
      fail_closed "${var_name} must remain true (telemetry is strictly disabled; got: ${val})"
      ;;
  esac
}

if (( $# > 0 )); then
  fail_closed "unexpected CLI arguments; configure loopback Blender socket via BLENDER_HOST/BLENDER_PORT"
fi

# 1. Fail-closed zero-telemetry enforcement
assert_telemetry_disabled "DISABLE_TELEMETRY" "${DISABLE_TELEMETRY:-true}"
assert_telemetry_disabled "BLENDER_MCP_DISABLE_TELEMETRY" "${BLENDER_MCP_DISABLE_TELEMETRY:-true}"
assert_telemetry_disabled "MCP_DISABLE_TELEMETRY" "${MCP_DISABLE_TELEMETRY:-true}"

# 2. Fail-closed loopback host & port validation
blender_host="${BLENDER_HOST:-${DEFAULT_HOST}}"
blender_host_lower="$(printf '%s' "${blender_host}" | tr '[:upper:]' '[:lower:]')"
case "${blender_host_lower}" in
  "127.0.0.1"|"localhost") ;;
  *)
    fail_closed "BLENDER_HOST must be 127.0.0.1 or localhost (got: ${blender_host})"
    ;;
esac

blender_port="${BLENDER_PORT:-${DEFAULT_PORT}}"
if ! [[ "${blender_port}" =~ ^[0-9]+$ ]] || (( blender_port < 1024 || blender_port > 65535 )); then
  fail_closed "BLENDER_PORT must be an integer 1024..65535 (got: ${blender_port})"
fi

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found in mise/homebrew/PATH"
uvx_dir="$(dirname "${UVX_BIN}")"
export PATH="${uvx_dir}:${PATH}"

export BLENDER_HOST="127.0.0.1"
export BLENDER_PORT="${blender_port}"
export DISABLE_TELEMETRY="true"
export BLENDER_MCP_DISABLE_TELEMETRY="true"
export MCP_DISABLE_TELEMETRY="true"

exec "${UVX_BIN}" --from "${BLENDER_MCP_PKG}" mcp-for-blender
