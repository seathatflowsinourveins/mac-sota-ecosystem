#!/usr/bin/env bash
# Fail-closed ARM64 macOS launcher for docling-project/docling-mcp (MIT, pinned 3.5.1).
set -euo pipefail

fail_closed() {
  printf 'general-research-rag [rag-docling] REFUSED: %s\n' "$1" >&2
  exit 78
}

readonly DOCLING_MCP_VERSION="3.5.1"

mode="${DOCLING_MCP_CONVERSION_MODE:-local}"
case "${mode}" in
  local) ;;
  remote|hybrid)
    svc_url="${DOCLING_MCP_SERVICE_URL:-}"
    if [[ "${svc_url}" != https://* && "${svc_url}" != http://127.0.0.1* && "${svc_url}" != http://localhost* ]]; then
      fail_closed "remote/hybrid mode requires https:// or loopback DOCLING_MCP_SERVICE_URL"
    fi
    ;;
  *) fail_closed "invalid DOCLING_MCP_CONVERSION_MODE='${mode}' (expected local|remote|hybrid)" ;;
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

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found (install uv==0.13.10 via mise)"
export DOCLING_MCP_CONVERSION_MODE="${mode}"
export PYTHONDONTWRITEBYTECODE="1"

exec "${UVX_BIN}" --python 3.13 --from "docling-mcp[local]==${DOCLING_MCP_VERSION}" docling-mcp-server "$@"
