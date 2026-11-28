#!/usr/bin/env bash
# Fail-closed loopback-only launcher for MIT DmitriyGolub/threejs-devtools-mcp (npm 0.5.0).
# Requires Node.js >=22.18 on macOS Apple Silicon (Bash 3.2 compatible).
set -euo pipefail

readonly THREEJS_MCP_PKG="threejs-devtools-mcp@0.5.0"

fail_closed() {
  printf 'creative-av-sota-mcp (threejs) REFUSED: %s\n' "$1" >&2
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
  fail_closed "unexpected CLI arguments for pure-stdio threejs-devtools-mcp launcher"
fi

# Guard optional dev-server host override if set by caller
if [[ -n "${HOST:-}" ]]; then
  host_lower="$(printf '%s' "${HOST}" | tr '[:upper:]' '[:lower:]')"
  case "${host_lower}" in
    "127.0.0.1"|"localhost") ;;
    *)
      fail_closed "HOST must be loopback 127.0.0.1 or localhost when set (got: ${HOST})"
      ;;
  esac
fi

NODE_BIN="$(resolve_bin node)" || fail_closed "node not found in mise/homebrew/PATH"
NPX_BIN="$(resolve_bin npx)" || fail_closed "npx not found in mise/homebrew/PATH"

node_ver_raw="$("${NODE_BIN}" -v 2>/dev/null || true)"
node_ver="${node_ver_raw#v}"
IFS='.' read -r node_major node_minor _ <<< "${node_ver}"
if ! [[ "${node_major:-}" =~ ^[0-9]+$ && "${node_minor:-}" =~ ^[0-9]+$ ]]; then
  fail_closed "unable to parse Node.js version from '${node_ver_raw}'"
fi
if ! { (( node_major == 22 && node_minor >= 18 )) || (( node_major >= 23 )); }; then
  fail_closed "Node.js ${node_ver_raw} unsupported by ${THREEJS_MCP_PKG} (requires >=22.18)"
fi

node_dir="$(dirname "${NODE_BIN}")"
npx_dir="$(dirname "${NPX_BIN}")"
export PATH="${node_dir}:${npx_dir}:${PATH}"

exec "${NPX_BIN}" -y "${THREEJS_MCP_PKG}"
