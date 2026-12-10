#!/usr/bin/env bash
# Dead-man precheck for a remote headless hub and paired thin-client viewer, run by an Orca automation.
# Exit 0 = something changed that a run should report (a new failure, a persistent failure after
#          DEADMAN_ALERT_INTERVAL_SECS, or a recovery).
# Exit 1 = healthy, or already reported. No LLM run happens on exit 1.
# Exit 2 = misconfigured required environment variables (fail-closed).
#
# Notes: SSH and Orca HTTP probes run at the application level (an SSH login and HTTP status check),
# never a bare TCP port test, because tailscale serve / port proxies can accept TCP while the
# underlying daemon is down.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: deadman_precheck.sh [--help]

Required environment variables (fail-closed if unset or empty):
  DEADMAN_HOST                  Remote peer hostname or Tailnet IP (no hardcoded default)
  DEADMAN_SSH_USER              Remote SSH username (no hardcoded default)

Optional environment variables:
  DEADMAN_SSH_PORT              Remote SSH port (default: 2222)
  DEADMAN_REMOTE_ORCA_PORT      Remote headless Orca HTTP port (default: 6768)
  DEADMAN_VIEWER_ORCA_PORT      Paired viewer Orca HTTP port (default: 6770)
  DEADMAN_STATE_DIR             State directory (default: ${XDG_STATE_HOME:-$HOME/.local/state}/mac-sota/deadman)
  DEADMAN_FAULT_DIR             Fault-record directory from precheck_guard.py (default: ${ORCA_PRECHECK_FAULT_DIR:-$DEADMAN_STATE_DIR})
  DEADMAN_STATE                 State file path (default: $DEADMAN_STATE_DIR/deadman-state)
  DEADMAN_RETRY_SLEEP_SECS      Seconds to wait before retry probe on failure (default: 20)
  DEADMAN_ALERT_INTERVAL_SECS   Repeat-alert interval in seconds (default: 3600)
  DEADMAN_NO_NOTIFY             Non-empty disables macOS osascript notifications
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if [[ -z "${DEADMAN_HOST:-}" ]]; then
  printf 'ERROR: DEADMAN_HOST must be set (fail-closed; no hardcoded default host).\n' >&2
  exit 2
fi
if [[ -z "${DEADMAN_SSH_USER:-}" ]]; then
  printf 'ERROR: DEADMAN_SSH_USER must be set (fail-closed; no hardcoded default user).\n' >&2
  exit 2
fi

HOST="${DEADMAN_HOST}"
SSH_USER="${DEADMAN_SSH_USER}"
SSH_PORT="${DEADMAN_SSH_PORT:-2222}"
REMOTE_ORCA_PORT="${DEADMAN_REMOTE_ORCA_PORT:-6768}"
VIEWER_ORCA_PORT="${DEADMAN_VIEWER_ORCA_PORT:-6770}"
STATE_DIR="${DEADMAN_STATE_DIR:-${XDG_STATE_HOME:-${HOME}/.local/state}/mac-sota/deadman}"
FAULT_DIR="${DEADMAN_FAULT_DIR:-${ORCA_PRECHECK_FAULT_DIR:-${STATE_DIR}}}"
STATE="${DEADMAN_STATE:-${STATE_DIR}/deadman-state}"
RETRY_SLEEP_SECS="${DEADMAN_RETRY_SLEEP_SECS:-20}"
ALERT_INTERVAL_SECS="${DEADMAN_ALERT_INTERVAL_SECS:-3600}"
SSH_BIN="${DEADMAN_SSH_BIN:-ssh}"
CURL_BIN="${DEADMAN_CURL_BIN:-curl}"
PYTHON_BIN="${DEADMAN_PYTHON_BIN:-python3}"

# Reject option-looking or shell/URL-unsafe host and user values (ssh/curl option injection).
case "${HOST}" in -*|*[!A-Za-z0-9._:%-]*) printf 'ERROR: invalid DEADMAN_HOST (must not start with - or contain unsafe characters).\n' >&2; exit 2 ;; esac
case "${SSH_USER}" in -*|*[!A-Za-z0-9._-]*) printf 'ERROR: invalid DEADMAN_SSH_USER (must not start with - or contain unsafe characters).\n' >&2; exit 2 ;; esac

valid_port() {
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  [[ "$((10#$1))" -ge 1 && "$((10#$1))" -le 65535 ]]
}
valid_port "${SSH_PORT}" || { printf 'ERROR: invalid DEADMAN_SSH_PORT=%s\n' "${SSH_PORT}" >&2; exit 2; }
valid_port "${REMOTE_ORCA_PORT}" || { printf 'ERROR: invalid DEADMAN_REMOTE_ORCA_PORT=%s\n' "${REMOTE_ORCA_PORT}" >&2; exit 2; }
valid_port "${VIEWER_ORCA_PORT}" || { printf 'ERROR: invalid DEADMAN_VIEWER_ORCA_PORT=%s\n' "${VIEWER_ORCA_PORT}" >&2; exit 2; }
case "${RETRY_SLEEP_SECS}" in ''|*[!0-9]*) printf 'ERROR: invalid DEADMAN_RETRY_SLEEP_SECS=%s\n' "${RETRY_SLEEP_SECS}" >&2; exit 2 ;; esac
case "${ALERT_INTERVAL_SECS}" in ''|*[!0-9]*) printf 'ERROR: invalid DEADMAN_ALERT_INTERVAL_SECS=%s\n' "${ALERT_INTERVAL_SECS}" >&2; exit 2 ;; esac

# A live HTTP plane answers 2xx, 3xx or a 4xx client/auth response. Connection failure
# (000, or 000000 from a doubled fallback), empty output, and 5xx are all unhealthy.
http_live() {
  [[ "$1" =~ ^(2[0-9][0-9]|3[0-9][0-9]|4[0-9][0-9])$ ]]
}

probe() {
  local f=""
  local remote_code=""
  local viewer_code=""

  if ! "${SSH_BIN}" -o BatchMode=yes -o ConnectTimeout=8 -o ControlMaster=no -o ControlPath=none \
    -p "${SSH_PORT}" -- "${SSH_USER}@${HOST}" true >/dev/null 2>&1; then
    f="${f} remote-ssh"
  fi
  remote_code="$("${CURL_BIN}" -s -o /dev/null -w '%{http_code}' --max-time 6 "http://${HOST}:${REMOTE_ORCA_PORT}/" 2>/dev/null)" || true
  if ! http_live "${remote_code}"; then
    f="${f} remote-orca"
  fi
  viewer_code="$("${CURL_BIN}" -s -o /dev/null -w '%{http_code}' --max-time 6 "http://${HOST}:${VIEWER_ORCA_PORT}/" 2>/dev/null)" || true
  if ! http_live "${viewer_code}"; then
    f="${f} viewer-orca"
  fi
  printf '%s\n' "${f}"
}

fails="$(probe)"
if [[ -n "${fails}" && "${RETRY_SLEEP_SECS}" -gt 0 ]]; then
  sleep "${RETRY_SLEEP_SECS}"
  fails="$(probe)"
fi

# A crashing precheck leaves a fault record (precheck_guard.py writes precheck-fault-<name>.json).
# A clean run removes it. Report one that has crashed at least twice, for more than 5 minutes,
# and was seen in the last 30 minutes (avoids stale weekend alarms).
if [[ -d "${FAULT_DIR}" ]]; then
  for rec in "${FAULT_DIR}"/precheck-fault-*.json; do
    [[ -f "${rec}" ]] || continue
    hit="$("${PYTHON_BIN}" -I -c 'import datetime, json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
now = datetime.datetime.now(datetime.timezone.utc)
first = datetime.datetime.fromisoformat(d["first_seen_utc"])
last = datetime.datetime.fromisoformat(d["last_seen_utc"])
ok = int(d.get("count") or 0) >= 2 and (now - first).total_seconds() > 300 and (now - last).total_seconds() < 1800
print(("precheck:" + str(d.get("name") or "unknown")) if ok else "")' "${rec}" 2>/dev/null || true)"
    if [[ -n "${hit}" ]]; then
      fails="${fails} ${hit}"
    fi
  done
fi

fails="$(printf '%s\n' "${fails}" | tr ' ' '\n' | awk 'NF && !seen[$0]++' | tr '\n' ' ' | sed 's/ $//')"

now="$(date +%s)"
last=""
last_at=0
if [[ -f "${STATE}" ]]; then
  last="$(sed -n '1p' "${STATE}")"
  last_at="$(sed -n '2p' "${STATE}")"
fi
case "${last_at}" in ''|*[!0-9]*) last_at=0 ;; esac

mkdir -p "$(dirname "${STATE}")"

if [[ -z "${fails}" ]]; then
  if [[ -n "${last}" ]]; then
    printf '\n%s\n' "${now}" > "${STATE}"
    printf 'RECOVERED (was: %s)\n' "${last}"
    exit 0
  fi
  exit 1
fi

if [[ "${fails}" != "${last}" ]] || [[ $((now - last_at)) -ge "${ALERT_INTERVAL_SECS}" ]]; then
  printf '%s\n%s\n' "${fails}" "${now}" > "${STATE}"
  if [[ -z "${DEADMAN_NO_NOTIFY:-}" && "$(uname -s)" == "Darwin" && -x /usr/bin/osascript ]]; then
    /usr/bin/osascript \
      -e 'on run argv' \
      -e 'display notification (item 2 of argv) with title (item 1 of argv)' \
      -e 'end run' \
      -- "SOTA dead-man: not answering" "${fails}" >/dev/null 2>&1 || true
  fi
  printf 'FAILING: %s\n' "${fails}"
  exit 0
fi
exit 1
