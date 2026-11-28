#!/usr/bin/env bash
# Fail-closed ARM64 macOS launcher for @tobilu/qmd (MIT, pinned 2.9.0).
set -euo pipefail

fail_closed() {
  printf 'general-research-rag [rag-qmd] REFUSED: %s\n' "$1" >&2
  exit 78
}

# Enforce pure stdio MCP transport: reject arbitrary CLI overrides (e.g. --http / --port / --host).
if (( $# > 0 )); then
  fail_closed "unexpected CLI arguments for pure-stdio QMD MCP launcher (use launchd com.mac-sota.qmd-daemon for 127.0.0.1:8181 HTTP mode)"
fi

# Enforce loopback-only if QMD_HOST is supplied
qmd_host="${QMD_HOST:-127.0.0.1}"
case "${qmd_host}" in
  127.0.0.1|localhost|::1) ;;
  *) fail_closed "QMD_HOST must be loopback (127.0.0.1/localhost/::1), got '${qmd_host}'" ;;
esac

resolve_bin() {
  local name="$1"
  local candidate
  for candidate in \
    "${HOME}/.local/share/mise/shims/${name}" \
    "${HOME}/.local/bin/${name}" \
    "/opt/homebrew/bin/${name}" \
    "$(command -v "${name}" 2>/dev/null || true)"; do
    if [[ -n "${candidate}" && -x "${candidate}" ]]; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done
  return 1
}

QMD_BIN="$(resolve_bin qmd)" || fail_closed "qmd binary not found (install via: npm install -g --save-exact @tobilu/qmd@2.9.0)"
export QMD_HOST="127.0.0.1"
exec "${QMD_BIN}" mcp
