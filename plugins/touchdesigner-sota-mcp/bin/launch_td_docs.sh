#!/usr/bin/env bash
# Offline-capable TouchDesigner Documentation & Python API MCP launcher (pure stdio).
# Wraps MIT r-spring/touchdesigner-mcp-server (npm @bottobot/td-mcp@2.8.0).
# Operates offline with zero runtime network traffic once the npm cache is warmed on first run.
set -euo pipefail

readonly TD_DOCS_PKG="@bottobot/td-mcp@2.8.0"

fail_closed() {
  printf 'touchdesigner-sota-mcp (docs) REFUSED: %s\n' "$1" >&2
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
  fail_closed "unexpected CLI arguments for pure-stdio offline docs server"
fi

NODE_BIN="$(resolve_bin node)" || fail_closed "node not found in mise/homebrew/PATH"
NPX_BIN="$(resolve_bin npx)" || fail_closed "npx not found in mise/homebrew/PATH"

node_ver_raw="$("${NODE_BIN}" -v 2>/dev/null || true)"
node_ver="${node_ver_raw#v}"
IFS='.' read -r node_major _ <<< "${node_ver}"
if ! [[ "${node_major:-}" =~ ^[0-9]+$ ]] || (( node_major < 18 )); then
  fail_closed "Node.js ${node_ver_raw} unsupported by ${TD_DOCS_PKG} (requires >=18.0.0)"
fi

node_dir="$(dirname "${NODE_BIN}")"
npx_dir="$(dirname "${NPX_BIN}")"
export PATH="${node_dir}:${npx_dir}:${PATH}"

exec "${NPX_BIN}" -y "${TD_DOCS_PKG}"
