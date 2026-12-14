#!/usr/bin/env bash
# Dead-man precheck for a remote headless hub and paired thin-client viewer, run by an Orca automation.
# Notification only. Exit 1 suppresses model dispatch on failures, recovery and idle.
# Exit 2 indicates misconfiguration. Only a successful notifier acknowledges an alert.
#
# Notes: SSH and Orca HTTP probes run at the application level (an SSH login and HTTP status check),
# never a bare TCP port test, because tailscale serve / port proxies can accept TCP while the
# underlying daemon is down.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: deadman_precheck.sh [--help | --json]

Required environment variables (fail-closed if unset or empty):
  DEADMAN_HOST                  Remote peer hostname or Tailnet IP (no hardcoded default)
  DEADMAN_SSH_USER              Remote SSH username (no hardcoded default)

Optional environment variables:
  DEADMAN_SSH_PORT              Remote SSH port (default: 2222)
  DEADMAN_REMOTE_ORCA_PORT      Remote headless Orca HTTP port (default: 6768)
  DEADMAN_VIEWER_ORCA_PORT      Paired viewer Orca HTTP port (default: 6770)
  DEADMAN_STATE_DIR             State directory (default: ${XDG_STATE_HOME:-$HOME/.local/state}/mac-sota/deadman)
  DEADMAN_FAULT_DIR             Fault-record directory from precheck_guard.py (default: ORCA_PRECHECK_FAULT_DIR or XDG mac-sota/precheck-faults)
  DEADMAN_STATE                 State file path (default: $DEADMAN_STATE_DIR/deadman-state)
  DEADMAN_RETRY_SLEEP_SECS      Seconds to wait before retry probe on failure (default: 20)
  DEADMAN_ALERT_INTERVAL_SECS   Repeat-alert interval in seconds (default: 3600)
  DEADMAN_NO_NOTIFY             Non-empty disables delivery (does not acknowledge)
  DEADMAN_NOTIFY_BIN            Executable receiving the message as argv[1], exit 0 confirms delivery
  DEADMAN_NOTIFY_TIMEOUT_SECS   Delivery timeout in seconds (default: 10)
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
FAULT_DIR="${DEADMAN_FAULT_DIR:-${ORCA_PRECHECK_FAULT_DIR:-${PRECHECK_GUARD_DIR:-${XDG_STATE_HOME:-${HOME}/.local/state}/mac-sota/precheck-faults}}}"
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

# A pending event survives failure, timeout or interruption. Only a confirmed
# delivery starts the repeat interval, including when reporting recovery.
"${PYTHON_BIN}" -I - "${fails}" "${FAULT_DIR}" "${STATE}" "${ALERT_INTERVAL_SECS}" "${1:-}" <<'PY'
import datetime
import fcntl
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

probes, directory, filename, interval, mode = sys.argv[1:]
state = Path(filename).expanduser()
state.parent.mkdir(parents=True, exist_ok=True)
lock = state.with_name(state.name + ".lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX)
now = datetime.datetime.now(datetime.timezone.utc)
faults = probes.split()
invalid = 0
for path in sorted(Path(directory).expanduser().glob("precheck-fault-*.json")):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        first = datetime.datetime.fromisoformat(data["first_seen_utc"])
        last = datetime.datetime.fromisoformat(data["last_seen_utc"])
        if not first <= last <= now:
            invalid += 1
            continue
        if (int(data["count"]) >= 2 and (now - first).total_seconds() > 300
                and (now - last).total_seconds() < 1800):
            faults.append("precheck:" + (data["name"] or "unknown"))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        invalid += 1

def record(current, acknowledged, previous):
    with tempfile.NamedTemporaryFile(mode="w", dir=state.parent, delete=False) as out:
        out.write(f"{current}\n{acknowledged}\n{previous}\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, state)

def notify(message):
    if os.environ.get("DEADMAN_NO_NOTIFY"):
        return False
    executable = os.environ.get("DEADMAN_NOTIFY_BIN")
    if executable:
        cmd = [executable, message]
    elif sys.platform == "darwin":
        cmd = ["/usr/bin/osascript", "-e", "on run argv", "-e",
               'display notification (item 1 of argv) with title "SOTA dead-man"',
               "-e", "end run", "--", message]
    else:
        return False
    try:
        timeout = float(os.environ.get("DEADMAN_NOTIFY_TIMEOUT_SECS", "10"))
        if not math.isfinite(timeout) or timeout <= 0:
            return False
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False).returncode == 0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False

current = " ".join(dict.fromkeys(faults))
lines = state.read_text().splitlines() if state.exists() else []
last, stamp, previous = (lines + ["", "", ""])[:3]
# Legacy two-line state was written before delivery, so it cannot acknowledge.
ack = int(stamp) if len(lines) == 3 and stamp.isdecimal() else 0
elapsed = now.timestamp() - ack
message = ""
if current:
    if current != last or not ack or not 0 <= elapsed < int(interval):
        message = "FAILING: " + current
elif not invalid and (last or previous):
    message = "RECOVERED (was: " + (last or previous) + ")"

delivered = False
if message:
    previous = "" if current else last or previous
    record(current, 0, previous)
    delivered = notify(message)
    if delivered:
        record(current, int(datetime.datetime.now(datetime.timezone.utc).timestamp()), "")
if mode == "--json":
    print(json.dumps({"detected": bool(current), "invalid_records": invalid,
                      "recorded": bool(message), "delivered": delivered,
                      "model_dispatch_allowed": False, "message": message}))
elif message:
    print(message)
PY
exit 1
