#!/usr/bin/env bash
# Read-only hybrid multi-model route probe for macOS Apple Silicon (<=1.5s per probe, zero secrets).
# Cascade: Noesis OmniRoute (:20128) -> Local Mac OmniRoute (127.0.0.1:20128) -> Local Ollama (127.0.0.1:11434) -> native_oauth.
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
NOESIS_OMNIROUTE_URL="${NOESIS_OMNIROUTE_URL:-https://${NOESIS_HOST}:20128/api/health}"
LOCAL_OMNIROUTE_URL="${LOCAL_OMNIROUTE_URL:-http://127.0.0.1:20128/api/health}"
LOCAL_OLLAMA_URL="${LOCAL_OLLAMA_URL:-http://127.0.0.1:11434/api/tags}"
PROBE_TIMEOUT="${PROBE_TIMEOUT_SECS:-1.5}"

probe_http() {
  local url="$1"
  if [[ "${DRY_RUN}" == true ]]; then
    printf 'dry-run'
    return 0
  fi
  local code
  code="$(curl -sS --max-time "${PROBE_TIMEOUT}" -o /dev/null -w '%{http_code}' "${url}" 2>/dev/null || echo "000")"
  if [[ "${code}" == "200" ]]; then
    printf 'up'
  else
    printf 'down'
  fi
}

noesis_state="$(probe_http "${NOESIS_OMNIROUTE_URL}")"
local_omni_state="$(probe_http "${LOCAL_OMNIROUTE_URL}")"
local_ollama_state="$(probe_http "${LOCAL_OLLAMA_URL}")"

active_route="native_oauth"
active_endpoint=""
if [[ "${noesis_state}" == "up" ]]; then
  active_route="noesis_omniroute"
  active_endpoint="${NOESIS_OMNIROUTE_URL%/api/health}/v1"
elif [[ "${local_omni_state}" == "up" ]]; then
  active_route="local_omniroute"
  active_endpoint="http://127.0.0.1:20128/v1"
elif [[ "${local_ollama_state}" == "up" ]]; then
  active_route="local_ollama"
  active_endpoint="http://127.0.0.1:11434"
fi

python3 - \
  "${active_route}" \
  "${active_endpoint}" \
  "${noesis_state}" \
  "${local_omni_state}" \
  "${local_ollama_state}" \
  "${NOESIS_OMNIROUTE_URL}" \
  "${LOCAL_OMNIROUTE_URL}" \
  "${LOCAL_OLLAMA_URL}" \
  "${PROBE_TIMEOUT}" \
  "${DRY_RUN}" <<'PY'
import datetime, json, sys
(
    active_route,
    active_endpoint,
    noesis_state,
    local_omni_state,
    local_ollama_state,
    noesis_url,
    local_omni_url,
    local_ollama_url,
    timeout_s,
    dry_run,
) = sys.argv[1:11]
print(json.dumps({
    "schema_version": "mac-sota.model-router-probe.v1",
    "probed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "dry_run": dry_run == "true",
    "probe_timeout_seconds": float(timeout_s),
    "active_route": active_route,
    "active_endpoint": active_endpoint or None,
    "interactive_native_oauth_preserved": True,
    "probes": {
        "noesis_omniroute": {"status": noesis_state, "health_url": noesis_url},
        "local_omniroute": {"status": local_omni_state, "health_url": local_omni_url},
        "local_ollama": {"status": local_ollama_state, "health_url": local_ollama_url},
        "native_oauth": {"status": "available", "note": "AGY App/CLI, Claude Code, Codex interactive default"},
    },
}, indent=2))
PY
