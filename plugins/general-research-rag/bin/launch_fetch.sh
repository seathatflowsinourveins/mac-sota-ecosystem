#!/usr/bin/env bash
# Fail-closed SSRF-hardened launcher for modelcontextprotocol/servers mcp-server-fetch (MIT, pinned 2026.11.27).
set -euo pipefail

fail_closed() {
  printf 'general-research-rag [rag-fetch] REFUSED: %s\n' "$1" >&2
  exit 78
}

readonly FETCH_MCP_VERSION="2026.11.27"

# Never permit disabling private/loopback/metadata SSRF protection
for arg in "$@"; do
  case "${arg}" in
    --allow-private-ips|--allow-private-ips=*)
      fail_closed "--allow-private-ips is forbidden (SSRF & metadata protection must remain active)"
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

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found (install uv==0.13.10 via mise)"
export PYTHONDONTWRITEBYTECODE="1"

exec "${UVX_BIN}" --python 3.13 "mcp-server-fetch==${FETCH_MCP_VERSION}" "$@"
