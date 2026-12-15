#!/usr/bin/env bash
# Read-only loopback local model route probe for macOS Apple Silicon (<=1.5s per probe, zero secrets).
# A healthy Bifrost endpoint also requires launcher admission. Fall back to direct Ollama, then native OAuth.
# Also probes optional loopback API-key-only omniroute-direct (127.0.0.1:20128, Lane-2 banked_api switch;
# consumer-OAuth proxying remains hard-banned and native login preserved per ADR-0004 2026-12-14 amendment).
# Accepts base URLs or bare origins via env overrides and strips path/query/fragment cleanly.
set -euo pipefail

DRY_RUN=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=true ;;
    -h|--help)
      printf 'Usage: model_router_probe.sh [--dry-run]\n'
      exit 0
      ;;
    *)
      printf 'ERROR: unknown option: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

LOCAL_BIFROST_RAW="${LOCAL_BIFROST_URL:-http://127.0.0.1:8080/v1}"
LOCAL_OLLAMA_RAW="${LOCAL_OLLAMA_URL:-http://127.0.0.1:11434}"
LOCAL_OMNIROUTE_RAW="${LOCAL_OMNIROUTE_URL:-http://127.0.0.1:20128}"
PROBE_TIMEOUT="${PROBE_TIMEOUT_SECS:-${NOESIS_PROBE_TIMEOUT_SECS:-1.5}}"

PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "${PYTHON_BIN}" ]] || ! [[ -x "${PYTHON_BIN}" ]] || ! "${PYTHON_BIN}" -c 'import json, urllib.parse' >/dev/null 2>&1 </dev/null; then
  PYTHON_BIN=""
  for _py in /usr/bin/python3 /opt/homebrew/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "${_py}" && -x "${_py}" ]] && "${_py}" -c 'import json, urllib.parse' >/dev/null 2>&1 </dev/null; then
      PYTHON_BIN="${_py}"
      break
    fi
  done
fi
[[ -n "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

# Fail-closed URL & timeout policy: local endpoints MUST be loopback HTTP with no forbidden broker/AirPlay/studio port.
if ! PROBE_CFG="$("${PYTHON_BIN}" - "${LOCAL_BIFROST_RAW}" "${LOCAL_OLLAMA_RAW}" "${LOCAL_OMNIROUTE_RAW}" "${PROBE_TIMEOUT}" <<'PY'
import math, sys
from urllib.parse import urlsplit, urlunsplit

local_bifrost_u, local_ollama_u, local_omniroute_u, timeout_raw = sys.argv[1:5]
loopback_hosts = {"127.0.0.1", "localhost", "::1"}
forbidden_loopback_ports = {
    4001, 4002, 5000, 7000, 7496, 7497, 8796, 8798, 9223,
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
    9200, 8181, 8210, 5250, 8280, 7775, 2918,
}

def parse_checked(label: str, url: str, extra_forbidden=None) -> str:
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ValueError(f"{label}: empty_or_control_char_url")
    parts = urlsplit(url)
    port = parts.port
    if parts.username is not None or parts.password is not None:
        raise ValueError(f"{label}: userinfo_forbidden")
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if not (scheme == "http" and host in loopback_hosts):
        raise ValueError(f"{label} must be loopback http://127.0.0.1|localhost")
    blocked = forbidden_loopback_ports | (extra_forbidden or set())
    if not port or port in blocked:
        raise ValueError(f"{label} uses missing or forbidden broker/CDP/AirPlay/studio/reserved port {port}")
    host_netloc = f"[{host}]" if ":" in host else host
    netloc = f"{host_netloc}:{port}"
    return urlunsplit((scheme, netloc, "", "", ""))

try:
    try:
        timeout_val = float(timeout_raw)
    except ValueError as exc:
        raise ValueError(f"invalid PROBE_TIMEOUT_SECS: {timeout_raw!r}") from exc
    if not math.isfinite(timeout_val) or timeout_val <= 0.0 or timeout_val > 1.5:
        raise ValueError(f"PROBE_TIMEOUT_SECS must be in (0, 1.5] per ADR-0004: {timeout_raw!r}")

    bifrost_origin = parse_checked("LOCAL_BIFROST_URL", local_bifrost_u, extra_forbidden={20128, 11434})
    ollama_origin = parse_checked("LOCAL_OLLAMA_URL", local_ollama_u, extra_forbidden={20128, 8080})
    omniroute_origin = parse_checked("LOCAL_OMNIROUTE_URL", local_omniroute_u, extra_forbidden={8080, 11434})
    print(bifrost_origin)
    print(ollama_origin)
    print(omniroute_origin)
except ValueError as exc:
    print(f"FAIL-CLOSED: {exc}", file=sys.stderr)
    sys.exit(1)
PY
)"
then
  exit 78
fi

LOCAL_BIFROST_ORIGIN=""
LOCAL_OLLAMA_BASE=""
LOCAL_OMNIROUTE_ORIGIN=""
{
  IFS= read -r LOCAL_BIFROST_ORIGIN
  IFS= read -r LOCAL_OLLAMA_BASE
  IFS= read -r LOCAL_OMNIROUTE_ORIGIN
} <<EOF
${PROBE_CFG}
EOF

LOCAL_BIFROST_BASE="${LOCAL_BIFROST_ORIGIN}/v1"
LOCAL_BIFROST_HEALTH_URL="${LOCAL_BIFROST_ORIGIN}/health"
LOCAL_OLLAMA_HEALTH_URL="${LOCAL_OLLAMA_BASE}/api/tags"
LOCAL_OMNIROUTE_BASE="${LOCAL_OMNIROUTE_ORIGIN}/v1"
LOCAL_OMNIROUTE_HEALTH_URL="${LOCAL_OMNIROUTE_ORIGIN}/api/health"

probe_http() {
  local url="$1"
  if [[ "${DRY_RUN}" == true ]]; then
    printf 'dry-run'
    return 0
  fi
  local code
  code="$(curl --disable -sS --noproxy '*' --max-time "${PROBE_TIMEOUT}" -o /dev/null -w '%{http_code}' "${url}" 2>/dev/null || echo "000")"
  if [[ "${code}" == "200" ]]; then
    printf 'up'
  else
    printf 'down'
  fi
}

admission="unchecked"
local_bifrost_state="unchecked"
if [[ "${DRY_RUN}" == true ]]; then
  local_bifrost_state="dry-run"
elif "$(dirname "${BASH_SOURCE[0]}")/launch_bifrost.py" --check-admission >/dev/null 2>&1; then
  admission="admitted"
  local_bifrost_state="$(probe_http "${LOCAL_BIFROST_HEALTH_URL}")"
else
  admission="refused"
fi
local_ollama_state="$(probe_http "${LOCAL_OLLAMA_HEALTH_URL}")"
omniroute_direct_state="$(probe_http "${LOCAL_OMNIROUTE_HEALTH_URL}")"

active_route="native_oauth"
active_endpoint=""
if [[ "${admission}" == "admitted" && "${local_bifrost_state}" == "up" ]]; then
  active_route="local_bifrost"
  active_endpoint="${LOCAL_BIFROST_BASE}"
elif [[ "${local_ollama_state}" == "up" ]]; then
  active_route="local_ollama"
  active_endpoint="${LOCAL_OLLAMA_BASE}"
fi

"${PYTHON_BIN}" - \
  "${active_route}" \
  "${active_endpoint}" \
  "${local_bifrost_state}" \
  "${admission}" \
  "${LOCAL_BIFROST_HEALTH_URL}" \
  "${LOCAL_BIFROST_BASE}" \
  "${local_ollama_state}" \
  "${LOCAL_OLLAMA_HEALTH_URL}" \
  "${LOCAL_OLLAMA_BASE}" \
  "${omniroute_direct_state}" \
  "${LOCAL_OMNIROUTE_HEALTH_URL}" \
  "${LOCAL_OMNIROUTE_BASE}" \
  "${PROBE_TIMEOUT}" \
  "${DRY_RUN}" <<'PY'
import datetime, json, sys
(
    active_route,
    active_endpoint,
    local_bifrost_state,
    admission,
    local_bifrost_health,
    local_bifrost_base,
    local_ollama_state,
    local_ollama_health,
    local_ollama_base,
    omniroute_direct_state,
    local_omniroute_health,
    local_omniroute_base,
    timeout_s,
    dry_run,
) = sys.argv[1:]
print(json.dumps({
    "schema_version": "mac-sota.model-router-probe.v1",
    "probed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "dry_run": dry_run == "true",
    "probe_timeout_seconds": float(timeout_s),
    "active_route": active_route,
    "active_endpoint": active_endpoint or None,
    "interactive_native_oauth_preserved": True,
    "consumer_oauth_proxy_banned": True,
    "banked_api_transport_switch": ["direct", "omniroute-direct"],
    "probes": {
        "local_bifrost": {"status": local_bifrost_state, "admission": admission, "health_url": local_bifrost_health, "base_url": local_bifrost_base},
        "local_ollama": {"status": local_ollama_state, "health_url": local_ollama_health, "base_url": local_ollama_base},
        "omniroute_direct": {
            "status": omniroute_direct_state,
            "api_key_only": True,
            "interactive_oauth_admitted": False,
            "emergency_fallback_required_false": True,
            "health_url": local_omniroute_health,
            "base_url": local_omniroute_base,
        },
        "native_oauth": {"status": "unchecked", "note": "AGY App/CLI, Claude Code, Codex, Gemini CLI, OpenCode, Pi interactive default"},
    },
}, indent=2))
PY
