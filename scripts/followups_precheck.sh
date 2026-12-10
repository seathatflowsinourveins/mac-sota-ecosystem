#!/usr/bin/env bash
# Precheck for scheduled dated follow-ups and remote-peer reboot detection.
# Exit 0 = follow-up or reboot verification due (wake automation).
# Exit 1 = nothing due (0-token idle skip).
# Exit 2 = misconfigured required environment variables (fail-closed).
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: followups_precheck.sh [--help]

Optional schedule check (evaluated first):
  FOLLOWUPS_SCHEDULE_DATES   Comma-separated YYYY-MM-DD dates (default: empty)
  FOLLOWUPS_TZ               IANA timezone for date check (default: UTC)

Remote reboot detection (evaluated when today is not in FOLLOWUPS_SCHEDULE_DATES
and FOLLOWUPS_PROOF_FILE does not exist):
  FOLLOWUPS_SSH_TARGET       Required SSH user@host (fail-closed if unset)
  FOLLOWUPS_SSH_PORT         SSH port (default: 2222)
  FOLLOWUPS_STATE_DIR        State directory (default: ${XDG_STATE_HOME:-$HOME/.local/state}/mac-sota/followups)
  FOLLOWUPS_ACK_FILE         Acknowledged boot timestamp file (default: $FOLLOWUPS_STATE_DIR/remote-boot-acknowledged)
  FOLLOWUPS_PROOF_FILE       Reboot-proof sentinel file (default: $FOLLOWUPS_STATE_DIR/reboot-proof-recorded)
  FOLLOWUPS_DEFAULT_ACK_BOOT Fallback acknowledged boot timestamp if FOLLOWUPS_ACK_FILE is absent
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

STATE_DIR="${FOLLOWUPS_STATE_DIR:-${XDG_STATE_HOME:-${HOME}/.local/state}/mac-sota/followups}"
ACK_FILE="${FOLLOWUPS_ACK_FILE:-${STATE_DIR}/remote-boot-acknowledged}"
PROOF_FILE="${FOLLOWUPS_PROOF_FILE:-${STATE_DIR}/reboot-proof-recorded}"
SCHEDULE_DATES="${FOLLOWUPS_SCHEDULE_DATES:-}"
TZ_NAME="${FOLLOWUPS_TZ:-UTC}"
SSH_TARGET="${FOLLOWUPS_SSH_TARGET:-}"
SSH_PORT="${FOLLOWUPS_SSH_PORT:-2222}"
SSH_BIN="${FOLLOWUPS_SSH_BIN:-ssh}"

case "${SSH_PORT}" in ''|*[!0-9]*) printf 'ERROR: invalid FOLLOWUPS_SSH_PORT=%s\n' "${SSH_PORT}" >&2; exit 2 ;; esac
if [[ "$((10#${SSH_PORT}))" -lt 1 || "$((10#${SSH_PORT}))" -gt 65535 ]]; then
  printf 'ERROR: invalid FOLLOWUPS_SSH_PORT=%s\n' "${SSH_PORT}" >&2
  exit 2
fi

if [[ -n "${SCHEDULE_DATES}" ]]; then
  today="$(TZ="${TZ_NAME}" date +%F)"
  IFS=',' read -r -a scheduled_items <<<"${SCHEDULE_DATES}"
  for item in "${scheduled_items[@]}"; do
    trimmed="$(printf '%s' "${item}" | tr -d '[:space:]')"
    if [[ -n "${trimmed}" && "${trimmed}" == "${today}" ]]; then
      exit 0
    fi
  done
fi

if [[ -e "${PROOF_FILE}" ]]; then
  exit 1
fi

ack=""
if [[ -f "${ACK_FILE}" ]]; then
  ack="$(cat "${ACK_FILE}" 2>/dev/null || true)"
fi
if [[ -z "${ack}" ]]; then
  ack="${FOLLOWUPS_DEFAULT_ACK_BOOT:-}"
fi
if [[ -z "${ack}" ]]; then
  printf 'ERROR: no acknowledged boot timestamp found (%s or FOLLOWUPS_DEFAULT_ACK_BOOT).\n' "${ACK_FILE}" >&2
  exit 2
fi

if [[ -z "${SSH_TARGET}" ]]; then
  printf 'ERROR: FOLLOWUPS_SSH_TARGET must be set (fail-closed; no hardcoded default host).\n' >&2
  exit 2
fi
# Reject option-looking targets (ssh option injection such as -oProxyCommand=...).
case "${SSH_TARGET}" in
  -*|*@-*|*[[:space:]]*)
    printf 'ERROR: invalid FOLLOWUPS_SSH_TARGET (must not start with - or contain whitespace).\n' >&2
    exit 2
    ;;
esac

boot="$("${SSH_BIN}" -o BatchMode=yes -o ConnectTimeout=8 -o ControlMaster=no -o ControlPath=none \
  -p "${SSH_PORT}" -- "${SSH_TARGET}" 'uptime -s' 2>/dev/null </dev/null || true)"
if [[ -z "${boot}" ]]; then
  # Remote hub unreachable; the dead-man automation reports that separately.
  exit 1
fi
if [[ "${boot}" == "${ack}" ]]; then
  exit 1
fi
exit 0
