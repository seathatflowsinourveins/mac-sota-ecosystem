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
    py_bin=""
    for py_cand in /usr/bin/python3 /opt/homebrew/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
      if [[ -n "${py_cand}" && -x "${py_cand}" ]] && "${py_cand}" -c 'import urllib.parse' >/dev/null 2>&1 </dev/null; then
        py_bin="${py_cand}"
        break
      fi
    done
    [[ -n "${py_bin}" ]] || fail_closed "python3 required to validate DOCLING_MCP_SERVICE_URL"
    if ! "${py_bin}" - "${svc_url}" <<'PY'
import sys
from urllib.parse import urlsplit

url = sys.argv[1]
forbidden_ports = {4001, 4002, 7496, 7497, 8796, 8798, 9223}
if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
    sys.exit(1)
try:
    parts = urlsplit(url)
    port = parts.port
except ValueError:
    sys.exit(1)
if parts.username is not None or parts.password is not None:
    sys.exit(1)
scheme = (parts.scheme or "").lower()
host = (parts.hostname or "").lower()
if not host or (port is not None and port in forbidden_ports):
    sys.exit(1)
if scheme == "https":
    sys.exit(0)
if scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
    sys.exit(0)
sys.exit(1)
PY
    then
      fail_closed "remote/hybrid mode requires strict https:// or loopback (127.0.0.1/localhost/::1) DOCLING_MCP_SERVICE_URL with zero userinfo or broker ports"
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

UVX_BIN="$(resolve_bin uvx)" || fail_closed "uvx not found (install uv==0.13.11 via mise)"
export DOCLING_MCP_CONVERSION_MODE="${mode}"
export PYTHONDONTWRITEBYTECODE="1"

exec "${UVX_BIN}" --python 3.13 --from "docling-mcp[local]==${DOCLING_MCP_VERSION}" docling-mcp-server "$@"
