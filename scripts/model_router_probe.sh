#!/usr/bin/env bash
# Read-only hybrid multi-model route probe for macOS Apple Silicon (<=1.5s per probe, zero secrets).
# Cascade: Noesis OmniRoute (:20128) -> Local Mac OmniRoute (127.0.0.1:20128) -> Local Ollama (127.0.0.1:11434) -> native_oauth.
# Accepts base URLs (e.g. .../v1), bare origins, or full health URLs via env overrides and derives exact endpoints cleanly.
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

NOESIS_HOST="${NOESIS_TAILSCALE_HOST:-noesis.example.ts.net}"
NOESIS_ALLOWED_TAILNET_SUFFIX="${NOESIS_ALLOWED_TAILNET_SUFFIX:-.ts.net}"
NOESIS_OMNIROUTE_RAW="${NOESIS_OMNIROUTE_URL:-https://${NOESIS_HOST}:20128/v1}"
LOCAL_OMNIROUTE_RAW="${LOCAL_OMNIROUTE_URL:-http://127.0.0.1:20128/v1}"
LOCAL_OLLAMA_RAW="${LOCAL_OLLAMA_URL:-http://127.0.0.1:11434}"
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

# Fail-closed URL & timeout policy: local endpoints MUST be loopback HTTP; remote Noesis MUST be HTTPS *<suffix> or loopback HTTP.
# Strip path, query, and fragment from all URLs (matching launch_noesis_xerj.sh) so tokenized query strings never leak into logs.
NOESIS_IS_PLACEHOLDER="false"
NOESIS_BASE=""
LOCAL_OMNI_BASE=""
LOCAL_OLLAMA_BASE=""
if ! PROBE_CFG="$("${PYTHON_BIN}" - "${NOESIS_OMNIROUTE_RAW}" "${LOCAL_OMNIROUTE_RAW}" "${LOCAL_OLLAMA_RAW}" "${NOESIS_ALLOWED_TAILNET_SUFFIX}" "${PROBE_TIMEOUT}" <<'PY'
import math, sys
from urllib.parse import urlsplit, urlunsplit

noesis_u, local_omni_u, local_ollama_u, suffix, timeout_raw = sys.argv[1:6]
suffix = suffix.strip().lower()
loopback_hosts = {"127.0.0.1", "localhost", "::1"}
forbidden_loopback_ports = {
    4001, 4002, 5000, 7000, 7496, 7497, 8796, 8798, 9223,
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
}

def parse_checked(url: str):
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ValueError("empty_or_control_char_url")
    parts = urlsplit(url)
    port = parts.port
    if parts.username is not None or parts.password is not None:
        raise ValueError("userinfo_forbidden")
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if not scheme or not host:
        raise ValueError("missing_scheme_or_host")
    host_netloc = f"[{host}]" if ":" in host else host
    netloc = f"{host_netloc}:{port}" if port is not None else host_netloc
    origin = urlunsplit((scheme, netloc, "", "", ""))
    return scheme, host, port, origin

try:
    try:
        timeout_val = float(timeout_raw)
    except ValueError as exc:
        raise ValueError(f"invalid PROBE_TIMEOUT_SECS: {timeout_raw!r}") from exc
    if not math.isfinite(timeout_val) or timeout_val <= 0.0 or timeout_val > 1.5:
        raise ValueError(f"PROBE_TIMEOUT_SECS must be in (0, 1.5] per ADR-0004: {timeout_raw!r}")

    if not suffix.startswith(".") or not suffix.endswith(".ts.net"):
        raise ValueError(f"invalid NOESIS_ALLOWED_TAILNET_SUFFIX: {suffix!r}")

    ns_scheme, ns_host, ns_port, ns_origin = parse_checked(noesis_u)
    is_placeholder = ns_host == "noesis.example.ts.net" or ns_host.endswith(".example.ts.net")
    if not (
        (ns_scheme == "https" and (is_placeholder or (ns_host.endswith(suffix) and len(ns_host) > len(suffix))))
        or (ns_scheme == "http" and ns_host in loopback_hosts)
    ):
        raise ValueError(f"NOESIS_OMNIROUTE_URL must be https://*{suffix} or loopback http")
    if ns_host in loopback_hosts and ns_port in forbidden_loopback_ports:
        raise ValueError(f"NOESIS_OMNIROUTE_URL uses forbidden broker/CDP/AirPlay port {ns_port}")

    local_origins = []
    for label, u in (("LOCAL_OMNIROUTE_URL", local_omni_u), ("LOCAL_OLLAMA_URL", local_ollama_u)):
        sc, ho, pt, origin = parse_checked(u)
        if not (sc == "http" and ho in loopback_hosts):
            raise ValueError(f"{label} must be loopback http://127.0.0.1|localhost")
        if pt in forbidden_loopback_ports:
            raise ValueError(f"{label} uses forbidden broker/CDP/AirPlay port {pt}")
        local_origins.append(origin)

    print("true" if is_placeholder else "false")
    print(ns_origin)
    print(local_origins[0])
    print(local_origins[1])
except ValueError as exc:
    print(f"FAIL-CLOSED: {exc}", file=sys.stderr)
    sys.exit(1)
PY
)"
then
  exit 78
fi

{
  IFS= read -r NOESIS_IS_PLACEHOLDER
  IFS= read -r NOESIS_BASE
  IFS= read -r LOCAL_OMNI_BASE
  IFS= read -r LOCAL_OLLAMA_BASE
} <<EOF
${PROBE_CFG}
EOF

NOESIS_HEALTH_URL="${NOESIS_BASE}/api/health"
NOESIS_V1_URL="${NOESIS_BASE}/v1"

LOCAL_OMNI_HEALTH_URL="${LOCAL_OMNI_BASE}/api/health"
LOCAL_OMNI_V1_URL="${LOCAL_OMNI_BASE}/v1"

LOCAL_OLLAMA_HEALTH_URL="${LOCAL_OLLAMA_BASE}/api/tags"

probe_http() {
  local url="$1"
  local accept_auth_codes="${2:-false}"
  if [[ "${DRY_RUN}" == true ]]; then
    printf 'dry-run'
    return 0
  fi
  local code
  code="$(curl -sS --noproxy '*' --max-time "${PROBE_TIMEOUT}" -o /dev/null -w '%{http_code}' "${url}" 2>/dev/null || echo "000")"
  if [[ "${code}" == "200" ]]; then
    printf 'up'
  elif [[ "${accept_auth_codes}" == "true" ]] && [[ "${code}" == "401" || "${code}" == "403" ]]; then
    printf 'up'
  else
    printf 'down'
  fi
}

if [[ "${DRY_RUN}" == true ]]; then
  noesis_state="dry-run"
elif [[ "${NOESIS_IS_PLACEHOLDER}" == "true" ]]; then
  # Never send external DNS/HTTPS traffic to the unconfigured example placeholder host.
  noesis_state="unconfigured_placeholder"
else
  noesis_state="$(probe_http "${NOESIS_HEALTH_URL}" true)"
fi
local_omni_state="$(probe_http "${LOCAL_OMNI_HEALTH_URL}" true)"
local_ollama_state="$(probe_http "${LOCAL_OLLAMA_HEALTH_URL}" false)"

active_route="native_oauth"
active_endpoint=""
if [[ "${noesis_state}" == "up" ]]; then
  active_route="noesis_omniroute"
  active_endpoint="${NOESIS_V1_URL}"
elif [[ "${local_omni_state}" == "up" ]]; then
  active_route="local_omniroute"
  active_endpoint="${LOCAL_OMNI_V1_URL}"
elif [[ "${local_ollama_state}" == "up" ]]; then
  active_route="local_ollama"
  active_endpoint="${LOCAL_OLLAMA_BASE}"
fi

"${PYTHON_BIN}" - \
  "${active_route}" \
  "${active_endpoint}" \
  "${noesis_state}" \
  "${local_omni_state}" \
  "${local_ollama_state}" \
  "${NOESIS_HEALTH_URL}" \
  "${NOESIS_V1_URL}" \
  "${LOCAL_OMNI_HEALTH_URL}" \
  "${LOCAL_OMNI_V1_URL}" \
  "${LOCAL_OLLAMA_HEALTH_URL}" \
  "${LOCAL_OLLAMA_BASE}" \
  "${PROBE_TIMEOUT}" \
  "${DRY_RUN}" <<'PY'
import datetime, json, sys
(
    active_route,
    active_endpoint,
    noesis_state,
    local_omni_state,
    local_ollama_state,
    noesis_health,
    noesis_base,
    local_omni_health,
    local_omni_base,
    local_ollama_health,
    local_ollama_base,
    timeout_s,
    dry_run,
) = sys.argv[1:14]
print(json.dumps({
    "schema_version": "mac-sota.model-router-probe.v1",
    "probed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "dry_run": dry_run == "true",
    "probe_timeout_seconds": float(timeout_s),
    "active_route": active_route,
    "active_endpoint": active_endpoint or None,
    "interactive_native_oauth_preserved": True,
    "probes": {
        "noesis_omniroute": {"status": noesis_state, "health_url": noesis_health, "base_url": noesis_base},
        "local_omniroute": {"status": local_omni_state, "health_url": local_omni_health, "base_url": local_omni_base},
        "local_ollama": {"status": local_ollama_state, "health_url": local_ollama_health, "base_url": local_ollama_base},
        "native_oauth": {"status": "available", "note": "AGY App/CLI, Claude Code, Codex interactive default"},
    },
}, indent=2))
PY
