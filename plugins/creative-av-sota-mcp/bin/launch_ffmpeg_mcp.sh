#!/usr/bin/env bash
# Fail-closed local launcher for MIT kevinwatt/ffmpeg-mcp-lite (PyPI ffmpeg-mcp-lite==0.2.2).
# Verifies Homebrew/local ffmpeg & ffprobe binaries before starting pure-stdio MCP. Bash 3.2 compatible.
set -euo pipefail

readonly FFMPEG_MCP_PKG="ffmpeg-mcp-lite==0.2.2"

fail_closed() {
  printf 'creative-av-sota-mcp (ffmpeg) REFUSED: %s\n' "$1" >&2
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
  fail_closed "unexpected CLI arguments for pure-stdio ffmpeg-mcp-lite launcher"
fi

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found in mise/homebrew/PATH"
FFMPEG_BIN="$(resolve_bin ffmpeg)" || fail_closed "ffmpeg not found (install via: brew install ffmpeg)"
FFPROBE_BIN="$(resolve_bin ffprobe)" || fail_closed "ffprobe not found (install via: brew install ffmpeg)"

uvx_dir="$(dirname "${UVX_BIN}")"
ffmpeg_dir="$(dirname "${FFMPEG_BIN}")"
ffprobe_dir="$(dirname "${FFPROBE_BIN}")"
export PATH="${uvx_dir}:${ffmpeg_dir}:${ffprobe_dir}:${PATH}"

exec "${UVX_BIN}" --from "${FFMPEG_MCP_PKG}" ffmpeg-mcp-lite
