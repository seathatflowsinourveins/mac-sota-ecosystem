#!/usr/bin/env bash
# Fail-closed ARM64 macOS launcher for microsoft/markitdown markitdown-mcp (MIT, pinned 0.0.1a8).
set -euo pipefail

fail_closed() {
  printf 'general-research-rag [rag-markitdown] REFUSED: %s\n' "$1" >&2
  exit 78
}

readonly MARKITDOWN_MCP_VERSION="0.0.1a8"

for arg in "$@"; do
  case "${arg}" in
    --http|--sse|--host|0.0.0.0)
      fail_closed "stdio transport only; network listener flag '${arg}' is refused"
      ;;
  esac
done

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

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found (install uv==0.13.12 via mise)"
export PYTHONDONTWRITEBYTECODE="1"

exec "${UVX_BIN}" --python 3.13 --from "markitdown-mcp==${MARKITDOWN_MCP_VERSION}" markitdown-mcp "$@"
