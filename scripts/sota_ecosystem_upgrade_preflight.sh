#!/usr/bin/env bash
# Read-only 3-plane Orca, CLI, and Layer-A pre-relaunch safety & version preflight.
# Safety guarantees:
#   - Strictly READ-ONLY: NEVER runs `orca open`, NEVER kills/restarts Orca.app,
#     LaunchAgents, remote orca-serve.service, or any containers.
#   - Strictly secret-free: NEVER reads .env*, age.txt, tokens, config.json, or auth files.
#   - Enforces MAC_BROKER_PORTS=0, optional operator-configured UTC blackout windows,
#     optional remote sealed-file SHA-256 verification, active-worker drain, and CLI readback.
#   - Bash 3.2+ compatible (macOS stock /bin/bash and Linux bash).
set -euo pipefail

export PATH="${PATH:-}:${HOME}/.local/share/mise/shims:${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

MODE="check"
JSON_OUTPUT=0
MAC_ONLY=0
POLICY_FILE="${PREFLIGHT_POLICY_FILE:-}"
REMOTE_SSH_TARGET="${REMOTE_SSH_TARGET:-${ORCA_REMOTE_SSH_TARGET:-}}"
REMOTE_SSH_PORT="${REMOTE_SSH_PORT:-${ORCA_REMOTE_SSH_PORT:-}}"
REMOTE_ORCA_ENV="${REMOTE_ORCA_ENV:-}"
VIEWER_ORCA_ENV="${VIEWER_ORCA_ENV:-}"
MAINTENANCE_WINDOWS_UTC="${PREFLIGHT_BLACKOUT_WINDOWS_UTC:-}"
REMOTE_SEALED_FILE_PATH="${PREFLIGHT_REMOTE_SEALED_FILE_PATH:-}"
REMOTE_SEALED_FILE_SHA256="${PREFLIGHT_REMOTE_SEALED_FILE_SHA256:-}"
FORBIDDEN_BROKER_PORTS_REGEX='(4001|4002|7496|7497|8796|8798|9223)'
PYTHON_BIN="${PREFLIGHT_PYTHON_BIN:-python3}"

usage() {
  cat <<'EOF'
Usage: sota_ecosystem_upgrade_preflight.sh [OPTIONS]

Strictly read-only 3-plane pre-relaunch safety, active-worker drain, MAC_BROKER_PORTS=0,
optional sealed-file SHA-256 check, and CLI/Orca version readback preflight.

Options:
  --check                 Run full read-only preflight audit (default).
                          Exits 0 when audit completes with zero hard safety invariant
                          violations (even if RELAUNCH_GATE=HOLD during maintenance or active work).
  --strict-relaunch-gate  Fail-closed GO/NO-GO gate. Exits 2 unless blackout windows are clear,
                          all configured planes are reachable, active working agents/workers == 0,
                          MAC_BROKER_PORTS=0, optional sealed-file SHA-256 matches, and viewer
                          has 0 local bots.
  --mac-only              Skip remote SSH and remote Orca environment probes.
  --policy-file PATH      Optional JSON policy file supplying maintenance_windows_utc,
                          remote_ssh_target, remote_ssh_port, remote_orca_env, viewer_orca_env,
                          remote_sealed_file_path, remote_sealed_file_sha256.
  --json                  Emit machine-readable redacted JSON summary to stdout.
  -h, --help              Show this help text.

Environment variables (zero hardcoded private hosts or domain hooks):
  REMOTE_SSH_TARGET / ORCA_REMOTE_SSH_TARGET  SSH user@host for remote peer readback
  REMOTE_SSH_PORT / ORCA_REMOTE_SSH_PORT      Remote SSH port (default: 2222)
  REMOTE_ORCA_ENV                             Optional remote Orca environment name
  VIEWER_ORCA_ENV                             Optional thin-client viewer Orca environment name
  PREFLIGHT_BLACKOUT_WINDOWS_UTC              Optional comma-separated UTC windows (e.g. mon-fri:1430-2100,daily:2300-0130)
  PREFLIGHT_REMOTE_SEALED_FILE_PATH           Optional remote path to verify SHA-256 over SSH
  PREFLIGHT_REMOTE_SEALED_FILE_SHA256         Expected 64-hex SHA-256 for PREFLIGHT_REMOTE_SEALED_FILE_PATH
  PREFLIGHT_POLICY_FILE                       Optional JSON policy file path
  PREFLIGHT_TEST_MODE=1                       Hermetic tests only: honors PREFLIGHT_LSOF_FIXTURE,
                                              PREFLIGHT_NOW_UTC, PREFLIGHT_DOW_UTC, PREFLIGHT_HHMM_UTC;
                                              --strict-relaunch-gate then always HOLDs (FIXTURE_IN_USE)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check)
      MODE="check"
      shift
      ;;
    --strict-relaunch-gate)
      MODE="strict"
      shift
      ;;
    --mac-only)
      MAC_ONLY=1
      shift
      ;;
    --policy-file)
      if [[ $# -lt 2 ]]; then
        printf 'Missing argument for --policy-file\n' >&2
        exit 64
      fi
      POLICY_FILE="$2"
      shift 2
      ;;
    --json)
      JSON_OUTPUT=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown argument: %s\n' "$1" >&2
      usage >&2
      exit 64
      ;;
  esac
done

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT
mkdir -p "${TMP_DIR}/gh-empty"

# Safely load optional JSON policy file (data-only, never sourced as shell code).
if [[ -n "${POLICY_FILE}" ]]; then
  if [[ ! -f "${POLICY_FILE}" ]]; then
    printf 'ERROR: policy file not found: %s\n' "${POLICY_FILE}" >&2
    exit 64
  fi
  POLICY_KV="$("${PYTHON_BIN}" - "${POLICY_FILE}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    doc = json.load(fh)
if not isinstance(doc, dict):
    sys.exit("Policy file root must be a JSON object")
def emit(key, val):
    if isinstance(val, list):
        val = ",".join(str(v) for v in val)
    if val is not None:
        s = str(val).replace("\n", " ").replace("\r", " ")
        print(f"{key}={s}")
emit("REMOTE_SSH_TARGET", doc.get("remote_ssh_target"))
emit("REMOTE_SSH_PORT", doc.get("remote_ssh_port"))
emit("REMOTE_ORCA_ENV", doc.get("remote_orca_env"))
emit("VIEWER_ORCA_ENV", doc.get("viewer_orca_env"))
emit("MAINTENANCE_WINDOWS_UTC", doc.get("maintenance_windows_utc"))
emit("REMOTE_SEALED_FILE_PATH", doc.get("remote_sealed_file_path"))
emit("REMOTE_SEALED_FILE_SHA256", doc.get("remote_sealed_file_sha256"))
PY
)"
  while IFS='=' read -r pk pv; do
    case "${pk}" in
      REMOTE_SSH_TARGET)
        if [[ -z "${REMOTE_SSH_TARGET}" && -n "${pv}" ]]; then REMOTE_SSH_TARGET="${pv}"; fi
        ;;
      REMOTE_SSH_PORT)
        if [[ -z "${REMOTE_SSH_PORT}" && -n "${pv}" ]]; then REMOTE_SSH_PORT="${pv}"; fi
        ;;
      REMOTE_ORCA_ENV)
        if [[ -z "${REMOTE_ORCA_ENV}" && -n "${pv}" ]]; then REMOTE_ORCA_ENV="${pv}"; fi
        ;;
      VIEWER_ORCA_ENV)
        if [[ -z "${VIEWER_ORCA_ENV}" && -n "${pv}" ]]; then VIEWER_ORCA_ENV="${pv}"; fi
        ;;
      MAINTENANCE_WINDOWS_UTC)
        if [[ -z "${MAINTENANCE_WINDOWS_UTC}" && -n "${pv}" ]]; then MAINTENANCE_WINDOWS_UTC="${pv}"; fi
        ;;
      REMOTE_SEALED_FILE_PATH)
        if [[ -z "${REMOTE_SEALED_FILE_PATH}" && -n "${pv}" ]]; then REMOTE_SEALED_FILE_PATH="${pv}"; fi
        ;;
      REMOTE_SEALED_FILE_SHA256)
        if [[ -z "${REMOTE_SEALED_FILE_SHA256}" && -n "${pv}" ]]; then REMOTE_SEALED_FILE_SHA256="${pv}"; fi
        ;;
    esac
  done <<<"${POLICY_KV}"
fi
REMOTE_SSH_PORT="${REMOTE_SSH_PORT:-2222}"

if [[ -n "${PREFLIGHT_ORCA_BIN:-}" ]]; then
  ORCA_BIN="${PREFLIGHT_ORCA_BIN}"
elif [[ -x "/Applications/Orca.app/Contents/Resources/bin/orca" ]]; then
  ORCA_BIN="/Applications/Orca.app/Contents/Resources/bin/orca"
elif command -v orca >/dev/null 2>&1; then
  ORCA_BIN="$(command -v orca)"
else
  ORCA_BIN=""
fi

HARD_FAILURES=()
HOLD_REASONS=()

add_hard_failure() {
  HARD_FAILURES+=("$1")
}

add_hold_reason() {
  HOLD_REASONS+=("$1")
}

# Hermetic fixtures/clock overrides are honored ONLY under explicit PREFLIGHT_TEST_MODE=1,
# and a strict GO/NO-GO gate never passes while fixtures are in use.
TEST_MODE=0
if [[ "${PREFLIGHT_TEST_MODE:-}" == "1" ]]; then
  TEST_MODE=1
  if [[ "${MODE}" == "strict" ]]; then
    add_hold_reason "FIXTURE_IN_USE"
  fi
fi
LSOF_FIXTURE=""
NOW_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
DOW_UTC="$(date -u '+%u')"
HHMM_UTC="$(date -u '+%H%M')"
if [[ "${TEST_MODE}" -eq 1 ]]; then
  LSOF_FIXTURE="${PREFLIGHT_LSOF_FIXTURE:-}"
  NOW_UTC="${PREFLIGHT_NOW_UTC:-${NOW_UTC}}"
  DOW_UTC="${PREFLIGHT_DOW_UTC:-${DOW_UTC}}"
  HHMM_UTC="${PREFLIGHT_HHMM_UTC:-${HHMM_UTC}}"
fi
CLOCK_VALID=1
HHMM_NUM=0
if [[ "${HHMM_UTC}" =~ ^[0-9]{4}$ && "${DOW_UTC}" =~ ^[1-7]$ ]]; then
  HHMM_NUM=$((10#${HHMM_UTC}))
else
  CLOCK_VALID=0
fi

# 1. Configurable UTC Maintenance Blackout Window Check (domain-neutral by default)
WINDOW_STATUS="OPEN"
WINDOW_DETAIL="No active UTC maintenance exclusion window configured"
if [[ "${CLOCK_VALID}" -eq 0 ]]; then
  WINDOW_STATUS="HOLD"
  WINDOW_DETAIL="Malformed UTC clock (dow/hhmm); fail-closed"
  add_hold_reason "MAINTENANCE_WINDOW_CLOCK_INVALID"
elif [[ -n "${MAINTENANCE_WINDOWS_UTC}" ]]; then
  WINDOW_CHECK="$("${PYTHON_BIN}" - "${MAINTENANCE_WINDOWS_UTC}" "${DOW_UTC}" "${HHMM_NUM}" <<'PY'
import re, sys
spec, dow_s, hhmm_s = sys.argv[1], sys.argv[2], sys.argv[3]
dow = int(dow_s)
hhmm = int(hhmm_s)
scopes = {"daily", "mon-fri", "sat-sun"}
span_re = re.compile(r"^([0-9]{4})-([0-9]{4})$")
windows = []
for raw in spec.split(","):
    tok = raw.strip().lower()
    if not tok:
        continue
    scope = "daily"
    span = tok
    if ":" in tok:
        scope, span = tok.split(":", 1)
    m = span_re.match(span)
    if scope not in scopes or m is None or int(m.group(1)) > 2400 or int(m.group(2)) > 2400:
        safe = re.sub(r"[^a-z0-9:_-]", "?", tok)[:40]
        print(f"HOLD|invalid window spec ({safe})|MAINTENANCE_WINDOW_SPEC_INVALID")
        sys.exit(0)
    windows.append((tok, scope, int(m.group(1)), int(m.group(2))))
for tok, scope, start_n, end_n in windows:
    day_ok = (scope == "daily") or (scope == "mon-fri" and 1 <= dow <= 5) or (scope == "sat-sun" and dow >= 6)
    if not day_ok:
        continue
    in_window = (start_n <= hhmm < end_n) if start_n <= end_n else (hhmm >= start_n or hhmm < end_n)
    if in_window:
        print(f"HOLD|Configured UTC maintenance exclusion active ({tok})|MAINTENANCE_WINDOW_{tok.upper().replace(':', '_').replace('-', '_')}")
        sys.exit(0)
print(f"OPEN|Outside configured UTC maintenance exclusion windows ({spec})|")
PY
)" || WINDOW_CHECK="HOLD|window evaluator failed (fail-closed)|MAINTENANCE_WINDOW_SPEC_INVALID"
  IFS='|' read -r WINDOW_STATUS WINDOW_DETAIL WINDOW_REASON <<<"${WINDOW_CHECK}"
  if [[ -n "${WINDOW_REASON:-}" ]]; then
    add_hold_reason "${WINDOW_REASON}"
  fi
fi

# 2. Local MAC_BROKER_PORTS=0 Verification (lsof + netstat on macOS, or lsof/ss fallback on Linux)
MAC_BROKER_STATUS="PASS"
MAC_LSOF_LISTEN_COUNT=0
MAC_NETSTAT_LISTEN_COUNT=0
MAC_BROKER_DETAIL=""
OS_NAME="$(uname -s)"

if [[ -n "${LSOF_FIXTURE}" && -f "${LSOF_FIXTURE}" ]]; then
  LSOF_OUT="$(cat "${LSOF_FIXTURE}")"
  MAC_LSOF_LISTEN_COUNT="$(printf '%s\n' "${LSOF_OUT}" | awk 'NR > 1 { c++ } END { print c + 0 }')"
  LSOF_HITS="$(printf '%s\n' "${LSOF_OUT}" | awk -v re=":${FORBIDDEN_BROKER_PORTS_REGEX}$" '
    NR > 1 {
      for (i = 1; i <= NF; i++) {
        if ($i ~ re) { print $1 ":" $2 ":" $i; break }
      }
    }
  ')"
  if [[ -n "${LSOF_HITS}" ]]; then
    MAC_BROKER_STATUS="FAIL"
    MAC_BROKER_DETAIL="Forbidden broker/CDP port(s): ${LSOF_HITS}"
    add_hard_failure "MAC_BROKER_PORTS_NONZERO_LSOF"
  else
    MAC_BROKER_DETAIL="0 forbidden broker/CDP ports (fixture lsof=${MAC_LSOF_LISTEN_COUNT} LISTEN rows)"
  fi
elif ! command -v lsof >/dev/null 2>&1; then
  MAC_BROKER_STATUS="FAIL"
  MAC_BROKER_DETAIL="lsof missing (fail-closed)"
  add_hard_failure "MAC_BROKER_TOOLS_MISSING"
else
  if LSOF_OUT="$(lsof -nP -iTCP -sTCP:LISTEN 2>&1)"; then
    MAC_LSOF_LISTEN_COUNT="$(printf '%s\n' "${LSOF_OUT}" | awk 'NR > 1 { c++ } END { print c + 0 }')"
    LSOF_HITS="$(printf '%s\n' "${LSOF_OUT}" | awk -v re=":${FORBIDDEN_BROKER_PORTS_REGEX}$" '
      NR > 1 {
        for (i = 1; i <= NF; i++) {
          if ($i ~ re) { print $1 ":" $2 ":" $i; break }
        }
      }
    ')"
    if [[ -n "${LSOF_HITS}" ]]; then
      MAC_BROKER_STATUS="FAIL"
      MAC_BROKER_DETAIL="Forbidden lsof broker/CDP port(s): ${LSOF_HITS}"
      add_hard_failure "MAC_BROKER_PORTS_NONZERO_LSOF"
    fi
  else
    MAC_BROKER_STATUS="FAIL"
    MAC_BROKER_DETAIL="lsof failed (fail-closed)"
    add_hard_failure "MAC_LSOF_FAILED"
  fi

  if [[ "${OS_NAME}" == "Darwin" ]]; then
    if command -v netstat >/dev/null 2>&1 && NETSTAT_OUT="$(netstat -anv -p tcp 2>&1)"; then
      MAC_NETSTAT_LISTEN_COUNT="$(printf '%s\n' "${NETSTAT_OUT}" | awk '$6 == "LISTEN" { c++ } END { print c + 0 }')"
      if [[ "${MAC_NETSTAT_LISTEN_COUNT}" -lt 1 ]]; then
        MAC_BROKER_STATUS="FAIL"
        MAC_BROKER_DETAIL="netstat observed 0 LISTEN sockets (fail-closed)"
        add_hard_failure "MAC_NETSTAT_EMPTY"
      fi
      NETSTAT_HITS="$(printf '%s\n' "${NETSTAT_OUT}" | awk -v re="\\.${FORBIDDEN_BROKER_PORTS_REGEX}$" '
        $6 == "LISTEN" && $4 ~ re { print $4 }
      ')"
      if [[ -n "${NETSTAT_HITS}" ]]; then
        MAC_BROKER_STATUS="FAIL"
        MAC_BROKER_DETAIL="Forbidden netstat broker/CDP port(s): ${NETSTAT_HITS}"
        add_hard_failure "MAC_BROKER_PORTS_NONZERO_NETSTAT"
      fi
    else
      MAC_BROKER_STATUS="FAIL"
      MAC_BROKER_DETAIL="netstat failed (fail-closed)"
      add_hard_failure "MAC_NETSTAT_FAILED"
    fi
  fi

  if [[ "${MAC_BROKER_STATUS}" == "PASS" ]]; then
    MAC_BROKER_DETAIL="0 forbidden broker/CDP ports (lsof=${MAC_LSOF_LISTEN_COUNT}, netstat=${MAC_NETSTAT_LISTEN_COUNT} LISTEN rows)"
  fi
fi

# 3. Local CLI Version & Safe Skill Readiness Readback
get_cmd_ver() {
  local bin="$1"
  local out=""
  shift
  if command -v "${bin}" >/dev/null 2>&1; then
    out="$("${bin}" "$@" </dev/null 2>&1 || true)"
    printf '%s\n' "${out}" | head -n 1 | tr -d '\r'
  else
    printf 'NOT_FOUND'
  fi
}

MAC_ORCA_APP_VER="NOT_FOUND"
if [[ -f "/Applications/Orca.app/Contents/Info.plist" ]] && command -v defaults >/dev/null 2>&1; then
  MAC_ORCA_APP_VER="$(defaults read /Applications/Orca.app/Contents/Info.plist CFBundleShortVersionString 2>/dev/null || printf 'UNKNOWN')"
fi
MAC_AGY_APP_VER="NOT_FOUND"
if [[ -f "/Applications/Antigravity.app/Contents/Info.plist" ]] && command -v defaults >/dev/null 2>&1; then
  MAC_AGY_APP_VER="$(defaults read /Applications/Antigravity.app/Contents/Info.plist CFBundleShortVersionString 2>/dev/null || printf 'UNKNOWN')"
fi
MAC_ORCA_CLI_VER="NOT_FOUND"
if [[ -n "${ORCA_BIN}" && -x "${ORCA_BIN}" ]]; then
  _orca_ver_out="$("${ORCA_BIN}" --version </dev/null 2>&1 || true)"
  MAC_ORCA_CLI_VER="$(printf '%s\n' "${_orca_ver_out}" | head -n 1 | tr -d '\r')"
fi
MAC_CLAUDE_VER="$(get_cmd_ver claude --version)"
MAC_CODEX_VER="$(get_cmd_ver codex --version)"
MAC_AGY_CLI_VER="$(get_cmd_ver agy --version)"
MAC_GH_VER="$(GH_CONFIG_DIR="${TMP_DIR}/gh-empty" get_cmd_ver gh --version)"
MAC_UV_VER="$(get_cmd_ver uv --version)"
if command -v mise >/dev/null 2>&1; then
  _mise_ver_out="$(mise --version </dev/null 2>&1 || true)"
  MAC_MISE_VER="$(printf '%s\n' "${_mise_ver_out}" | tail -n 1 | tr -d '\r')"
else
  MAC_MISE_VER="NOT_FOUND"
fi
MAC_RUFF_VER="$(get_cmd_ver ruff --version)"
MAC_TY_VER="$(get_cmd_ver ty --version)"
MAC_NODE_VER="$(get_cmd_ver node --version)"
MAC_NPM_VER="$(get_cmd_ver npm --version)"
MAC_PYTHON_VER="$(get_cmd_ver "${PYTHON_BIN}" --version)"

MAC_SKILLS_STATUS="UNKNOWN"
MAC_SKILLS_DIGEST=""
MAC_SKILLS_SUMMARY=""
if [[ -n "${ORCA_BIN}" && -x "${ORCA_BIN}" ]]; then
  if SKILLS_DRY_JSON="$("${ORCA_BIN}" skills update --all --dry-run --json 2>&1)"; then
    PARSED_SKILLS="$("${PYTHON_BIN}" - "${SKILLS_DRY_JSON}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    digest = d.get("planDigest", "")
    skills = d.get("plan", {}).get("skills", [])
    kinds = {}
    names = []
    for sk in skills:
        names.append(sk.get("name", ""))
        for op in sk.get("ops", []):
            k = op.get("kind", "unknown")
            kinds[k] = kinds.get(k, 0) + 1
    status = "CLEAN_KEEP" if set(kinds.keys()) <= {"keep"} and len(skills) > 0 else "NEEDS_UPDATE"
    print(f"{status}|{digest}|{','.join(names)}|{kinds}")
except Exception as exc:
    print(f"PARSE_ERR||{exc}|{{}}")
PY
)"
    IFS='|' read -r MAC_SKILLS_STATUS MAC_SKILLS_DIGEST MAC_SKILLS_NAMES MAC_SKILLS_KINDS <<<"${PARSED_SKILLS}"
    MAC_SKILLS_SUMMARY="${MAC_SKILLS_NAMES} (${MAC_SKILLS_KINDS})"
  else
    MAC_SKILLS_STATUS="ERROR"
    MAC_SKILLS_SUMMARY="orca skills update --all --dry-run failed"
  fi
fi

# 4. Local Orca Runtime & Active Worker Drain Check
MAC_RUNTIME_STATE="UNKNOWN"
MAC_RUNTIME_VER="UNKNOWN"
MAC_ACTIVE_CHATS="-1"
MAC_ACTIVE_WORKERS="-1"
MAC_DRAIN_STATUS="UNKNOWN"

if [[ -n "${ORCA_BIN}" && -x "${ORCA_BIN}" ]]; then
  MAC_STATUS_RAW="$("${ORCA_BIN}" status --json 2>&1 || true)"
  PARSED_MAC_RT="$("${PYTHON_BIN}" - "${MAC_STATUS_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if d.get("ok"):
        rt = d.get("result", {}).get("runtime", {})
        print(f"OK|{rt.get('state','unknown')}|{rt.get('appVersion','unknown')}")
    else:
        err = d.get("error", {})
        code = err.get("code", "error")
        print(f"ERR|{code}|unknown")
except Exception:
    print("ERR|parse_error|unknown")
PY
)"
  IFS='|' read -r MAC_RT_OK MAC_RUNTIME_STATE MAC_RUNTIME_VER <<<"${PARSED_MAC_RT}"
  if [[ "${MAC_RT_OK}" == "OK" ]]; then
    MAC_AGENTS_RAW="$("${ORCA_BIN}" agent list --json 2>&1 || true)"
    MAC_ACTIVE_CHATS="$("${PYTHON_BIN}" - "${MAC_AGENTS_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not d.get("ok"):
        print(-1)
    else:
        agents = d.get("result", {}).get("agents", [])
        active = [a for a in agents if a.get("state") not in ("done", "idle", "exited", None)]
        print(len(active))
except Exception:
    print(-1)
PY
)"
    MAC_WORKERS_RAW="$("${ORCA_BIN}" orchestration worker-list --json 2>&1 || true)"
    MAC_ACTIVE_WORKERS="$("${PYTHON_BIN}" - "${MAC_WORKERS_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not d.get("ok"):
        print(-1)
    else:
        workers = d.get("result", {}).get("workers", [])
        live = [w for w in workers if w.get("liveness") not in ("exited", "stopped", None) and w.get("state") not in ("succeeded", "failed", "stopped", "abandoned")]
        print(len(live))
except Exception:
    print(-1)
PY
)"
    if [[ "${MAC_ACTIVE_CHATS}" -gt 0 || "${MAC_ACTIVE_WORKERS}" -gt 0 ]]; then
      MAC_DRAIN_STATUS="ACTIVE_WORK"
      add_hold_reason "MAC_ACTIVE_CHATS=${MAC_ACTIVE_CHATS}_WORKERS=${MAC_ACTIVE_WORKERS}"
    elif [[ "${MAC_ACTIVE_CHATS}" -eq 0 && "${MAC_ACTIVE_WORKERS}" -eq 0 ]]; then
      MAC_DRAIN_STATUS="DRAINED"
    else
      MAC_DRAIN_STATUS="UNVERIFIED"
      add_hold_reason "MAC_DRAIN_UNVERIFIED"
    fi
  elif [[ "${MAC_RUNTIME_STATE}" == "runtime_access_denied" ]]; then
    MAC_DRAIN_STATUS="SANDBOX_BLOCKED"
    add_hold_reason "MAC_ORCA_RUNTIME_SANDBOX_BLOCKED"
  else
    MAC_DRAIN_STATUS="UNREACHABLE"
    add_hold_reason "MAC_ORCA_RUNTIME_${MAC_RUNTIME_STATE}"
  fi
else
  MAC_DRAIN_STATUS="UNVERIFIED"
  add_hold_reason "MAC_ORCA_CLI_MISSING"
fi

# 5. Optional Remote Headless Peer & Viewer Orca + SSH Readback
REMOTE_RUNTIME_STATE="SKIPPED"
REMOTE_RUNTIME_VER="SKIPPED"
REMOTE_ACTIVE_CHATS="-1"
REMOTE_DRAIN_STATUS="SKIPPED"
VIEWER_RUNTIME_STATE="SKIPPED"
VIEWER_RUNTIME_VER="SKIPPED"
VIEWER_LOCAL_BOTS="-1"
REMOTE_SSH_STATUS="SKIPPED"
REMOTE_ORCA_IDE_VER="SKIPPED"
REMOTE_ORCAD_VER="SKIPPED"
REMOTE_BIND_16768="SKIPPED"
REMOTE_SERVICE_STATE="SKIPPED"
REMOTE_SEALED_SHA="SKIPPED"
REMOTE_SEALED_STATUS="SKIPPED"
REMOTE_DOCKER_COUNT="SKIPPED"
REMOTE_CLAUDE_VER="SKIPPED"
REMOTE_CODEX_VER="SKIPPED"
REMOTE_AGY_VER="SKIPPED"
REMOTE_UV_VER="SKIPPED"
REMOTE_MISE_VER="SKIPPED"
REMOTE_RUFF_VER="SKIPPED"
REMOTE_TY_VER="SKIPPED"
REMOTE_NODE_VER="SKIPPED"
REMOTE_PYTHON_VER="SKIPPED"

if [[ "${MAC_ONLY}" -eq 0 ]]; then
  if [[ -n "${ORCA_BIN}" && -x "${ORCA_BIN}" && -n "${REMOTE_ORCA_ENV}" ]]; then
    REMOTE_RT_RAW="$("${ORCA_BIN}" status --environment "${REMOTE_ORCA_ENV}" --json 2>&1 || true)"
    PARSED_REMOTE_RT="$("${PYTHON_BIN}" - "${REMOTE_RT_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if d.get("ok"):
        rt = d.get("result", {}).get("runtime", {})
        print(f"OK|{rt.get('state','unknown')}|{rt.get('appVersion','unknown')}")
    else:
        print(f"ERR|{d.get('error',{}).get('code','error')}|unknown")
except Exception:
    print("ERR|parse_error|unknown")
PY
)"
    IFS='|' read -r REMOTE_RT_OK REMOTE_RUNTIME_STATE REMOTE_RUNTIME_VER <<<"${PARSED_REMOTE_RT}"
    if [[ "${REMOTE_RT_OK}" == "OK" ]]; then
      REMOTE_AGENTS_RAW="$("${ORCA_BIN}" agent list --environment "${REMOTE_ORCA_ENV}" --json 2>&1 || true)"
      REMOTE_ACTIVE_CHATS="$("${PYTHON_BIN}" - "${REMOTE_AGENTS_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not d.get("ok"):
        print(-1)
    else:
        agents = d.get("result", {}).get("agents", [])
        active = [a for a in agents if a.get("state") not in ("done", "idle", "exited", None)]
        print(len(active))
except Exception:
    print(-1)
PY
)"
      if [[ "${REMOTE_ACTIVE_CHATS}" -gt 0 ]]; then
        REMOTE_DRAIN_STATUS="ACTIVE_WORK"
        add_hold_reason "REMOTE_ACTIVE_CHATS=${REMOTE_ACTIVE_CHATS}"
      elif [[ "${REMOTE_ACTIVE_CHATS}" -eq 0 ]]; then
        REMOTE_DRAIN_STATUS="DRAINED"
      else
        REMOTE_DRAIN_STATUS="UNVERIFIED"
        add_hold_reason "REMOTE_DRAIN_UNVERIFIED"
      fi
    elif [[ "${REMOTE_RUNTIME_STATE}" == "runtime_access_denied" ]]; then
      REMOTE_DRAIN_STATUS="SANDBOX_BLOCKED"
      add_hold_reason "REMOTE_ORCA_RUNTIME_SANDBOX_BLOCKED"
    else
      REMOTE_DRAIN_STATUS="UNREACHABLE"
      add_hold_reason "REMOTE_ORCA_RUNTIME_${REMOTE_RUNTIME_STATE}"
    fi
  fi

  if [[ -n "${ORCA_BIN}" && -x "${ORCA_BIN}" && -n "${VIEWER_ORCA_ENV}" ]]; then
    VIEWER_RT_RAW="$("${ORCA_BIN}" status --environment "${VIEWER_ORCA_ENV}" --json 2>&1 || true)"
    PARSED_VIEWER_RT="$("${PYTHON_BIN}" - "${VIEWER_RT_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if d.get("ok"):
        rt = d.get("result", {}).get("runtime", {})
        print(f"OK|{rt.get('state','unknown')}|{rt.get('appVersion','unknown')}")
    else:
        print(f"ERR|{d.get('error',{}).get('code','error')}|unknown")
except Exception:
    print("ERR|parse_error|unknown")
PY
)"
    IFS='|' read -r VIEWER_RT_OK VIEWER_RUNTIME_STATE VIEWER_RUNTIME_VER <<<"${PARSED_VIEWER_RT}"
    if [[ "${VIEWER_RT_OK}" == "OK" ]]; then
      VIEWER_BOTS_RAW="$("${ORCA_BIN}" bot list --environment "${VIEWER_ORCA_ENV}" --json 2>&1 || true)"
      VIEWER_LOCAL_BOTS="$("${PYTHON_BIN}" - "${VIEWER_BOTS_RAW}" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    if not d.get("ok"):
        print(-1)
    else:
        bots = [b for b in d.get("result", {}).get("bots", []) if b.get("server") is None]
        print(len(bots))
except Exception:
    print(-1)
PY
)"
      if [[ "${VIEWER_LOCAL_BOTS}" -gt 0 ]]; then
        add_hard_failure "VIEWER_LOCAL_BOTS_NONZERO=${VIEWER_LOCAL_BOTS}"
      elif [[ "${VIEWER_LOCAL_BOTS}" -lt 0 ]]; then
        add_hold_reason "VIEWER_BOTS_UNVERIFIED"
      fi
    elif [[ "${VIEWER_RUNTIME_STATE}" == "runtime_access_denied" ]]; then
      add_hold_reason "VIEWER_ORCA_RUNTIME_SANDBOX_BLOCKED"
    else
      add_hold_reason "VIEWER_ORCA_RUNTIME_${VIEWER_RUNTIME_STATE}"
    fi
  fi

  SSH_CONFIG_VALID=1
  if [[ -n "${REMOTE_SSH_TARGET}" ]]; then
    # Reject option-looking targets (ssh option injection such as -oProxyCommand=...).
    case "${REMOTE_SSH_TARGET}" in -*|*@-*|*[[:space:]]*) SSH_CONFIG_VALID=0 ;; esac
    if [[ ! "${REMOTE_SSH_PORT}" =~ ^[0-9]+$ ]] || [[ "$((10#${REMOTE_SSH_PORT}))" -lt 1 || "$((10#${REMOTE_SSH_PORT}))" -gt 65535 ]]; then
      SSH_CONFIG_VALID=0
    fi
  fi

  if [[ -n "${REMOTE_SSH_TARGET}" && "${SSH_CONFIG_VALID}" -eq 0 ]]; then
    REMOTE_SSH_STATUS="INVALID_CONFIG"
    REMOTE_SEALED_STATUS="UNVERIFIED"
    add_hard_failure "REMOTE_SSH_CONFIG_INVALID"
  elif [[ -n "${REMOTE_SSH_TARGET}" ]]; then
    SSH_PROBE_OUT=""
    if SSH_PROBE_OUT="$(ssh -o BatchMode=yes -o ConnectTimeout=5 -p "${REMOTE_SSH_PORT}" -- "${REMOTE_SSH_TARGET}" \
      'export PATH="$HOME/.local/npm-global/bin:$HOME/.local/share/mise/shims:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
printf "ORCA_IDE=%s\n" "$(orca-ide --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "ORCAD_VER=%s\n" "$(cat "$HOME/.local/opt/orca-server/orcad/.version" 2>/dev/null || echo UNKNOWN)"
printf "BIND_16768=%s\n" "$(ss -tln 2>/dev/null | awk '\''$4 == "127.0.0.1:16768" { print $4 }'\'' | head -n 1 || true)"
printf "SERVICE=%s\n" "$(systemctl --user show -p ActiveState --value orca-serve.service 2>/dev/null || echo UNKNOWN)"
printf "DOCKER_UP=%s\n" "$(docker ps -q 2>/dev/null | wc -l | tr -d " ")"
printf "CLAUDE=%s\n" "$(claude --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "CODEX=%s\n" "$(codex --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "AGY=%s\n" "$(agy --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "UV=%s\n" "$(uv --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "MISE=%s\n" "$(mise --version 2>&1 | tail -n 1 || echo NOT_FOUND)"
printf "RUFF=%s\n" "$(ruff --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "TY=%s\n" "$(ty --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "NODE=%s\n" "$(node --version 2>&1 | head -n 1 || echo NOT_FOUND)"
printf "PYTHON=%s\n" "$(python3 --version 2>&1 | head -n 1 || echo NOT_FOUND)"
' 2>&1)"; then
      REMOTE_SSH_STATUS="OK"
      while IFS='=' read -r k v; do
        case "${k}" in
          ORCA_IDE) REMOTE_ORCA_IDE_VER="${v}" ;;
          ORCAD_VER) REMOTE_ORCAD_VER="${v}" ;;
          BIND_16768) REMOTE_BIND_16768="${v:-MISSING}" ;;
          SERVICE) REMOTE_SERVICE_STATE="${v}" ;;
          DOCKER_UP) REMOTE_DOCKER_COUNT="${v}" ;;
          CLAUDE) REMOTE_CLAUDE_VER="${v}" ;;
          CODEX) REMOTE_CODEX_VER="${v}" ;;
          AGY) REMOTE_AGY_VER="${v}" ;;
          UV) REMOTE_UV_VER="${v}" ;;
          MISE) REMOTE_MISE_VER="${v}" ;;
          RUFF) REMOTE_RUFF_VER="${v}" ;;
          TY) REMOTE_TY_VER="${v}" ;;
          NODE) REMOTE_NODE_VER="${v}" ;;
          PYTHON) REMOTE_PYTHON_VER="${v}" ;;
        esac
      done <<<"${SSH_PROBE_OUT}"

      if [[ -n "${REMOTE_SEALED_FILE_PATH}" && -n "${REMOTE_SEALED_FILE_SHA256}" ]]; then
        if [[ ! "${REMOTE_SEALED_FILE_SHA256}" =~ ^[0-9a-f]{64}$ ]]; then
          REMOTE_SEALED_SHA="INVALID_EXPECTED"
          REMOTE_SEALED_STATUS="FAIL"
          add_hard_failure "REMOTE_SEALED_FILE_SHA256_INVALID"
        else
          # Quote the path for the remote shell and feed the script on stdin, so neither
          # the Python source nor the path is re-split or executed by the remote shell.
          printf -v remote_path_q '%q' "${REMOTE_SEALED_FILE_PATH}"
          REMOTE_SEALED_SHA="$(ssh -o BatchMode=yes -o ConnectTimeout=5 -p "${REMOTE_SSH_PORT}" -- "${REMOTE_SSH_TARGET}" \
            "python3 - ${remote_path_q}" 2>/dev/null <<'PY'
import hashlib, pathlib, sys
p = pathlib.Path(sys.argv[1])
print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "MISSING")
PY
)" || REMOTE_SEALED_SHA="ERROR"
          if [[ "${REMOTE_SEALED_SHA}" == "${REMOTE_SEALED_FILE_SHA256}" ]]; then
            REMOTE_SEALED_STATUS="PASS"
          else
            REMOTE_SEALED_STATUS="FAIL"
            add_hard_failure "REMOTE_SEALED_FILE_SHA256_MISMATCH"
          fi
        fi
      else
        REMOTE_SEALED_STATUS="NOT_CONFIGURED"
      fi

      if [[ "${REMOTE_BIND_16768}" != "127.0.0.1:16768" ]]; then
        add_hold_reason "REMOTE_BIND_16768=${REMOTE_BIND_16768}"
      fi
    else
      if printf '%s' "${SSH_PROBE_OUT}" | grep -qi "Operation not permitted"; then
        REMOTE_SSH_STATUS="SANDBOX_BLOCKED"
        add_hold_reason "REMOTE_SSH_SANDBOX_BLOCKED"
      else
        REMOTE_SSH_STATUS="UNREACHABLE"
        add_hold_reason "REMOTE_SSH_UNREACHABLE"
      fi
      REMOTE_SEALED_STATUS="UNVERIFIED"
    fi
  else
    REMOTE_SSH_STATUS="UNCONFIGURED"
    add_hold_reason "REMOTE_SSH_TARGET_UNCONFIGURED"
  fi
else
  add_hold_reason "MAC_ONLY_SKIPPED_REMOTE_PLANES"
fi

# 6. Final Verdict (Bash 3.2 safe empty-array handling)
RELAUNCH_GATE="GO"
if [[ "${#HARD_FAILURES[@]}" -gt 0 ]]; then
  RELAUNCH_GATE="NO_GO_HARD_INVARIANT_FAILURE"
elif [[ "${#HOLD_REASONS[@]}" -gt 0 ]]; then
  RELAUNCH_GATE="HOLD"
fi

HARD_FAILURES_CSV=""
if [[ "${#HARD_FAILURES[@]}" -gt 0 ]]; then
  HARD_FAILURES_CSV="$(IFS=,; printf '%s' "${HARD_FAILURES[*]}")"
fi
HOLD_REASONS_CSV=""
if [[ "${#HOLD_REASONS[@]}" -gt 0 ]]; then
  HOLD_REASONS_CSV="$(IFS=,; printf '%s' "${HOLD_REASONS[*]}")"
fi

if [[ "${JSON_OUTPUT}" -eq 1 ]]; then
  "${PYTHON_BIN}" - \
    "${NOW_UTC}" "${MODE}" "${RELAUNCH_GATE}" "${WINDOW_STATUS}" "${WINDOW_DETAIL}" \
    "${MAC_BROKER_STATUS}" "${MAC_BROKER_DETAIL}" \
    "${MAC_ORCA_APP_VER}" "${MAC_ORCA_CLI_VER}" "${MAC_AGY_APP_VER}" "${MAC_AGY_CLI_VER}" \
    "${MAC_CLAUDE_VER}" "${MAC_CODEX_VER}" "${MAC_GH_VER}" "${MAC_UV_VER}" "${MAC_MISE_VER}" \
    "${MAC_RUFF_VER}" "${MAC_TY_VER}" "${MAC_NODE_VER}" "${MAC_NPM_VER}" "${MAC_PYTHON_VER}" \
    "${MAC_SKILLS_STATUS}" "${MAC_SKILLS_DIGEST}" \
    "${MAC_RUNTIME_STATE}" "${MAC_RUNTIME_VER}" "${MAC_ACTIVE_CHATS}" "${MAC_ACTIVE_WORKERS}" "${MAC_DRAIN_STATUS}" \
    "${REMOTE_RUNTIME_STATE}" "${REMOTE_RUNTIME_VER}" "${REMOTE_ACTIVE_CHATS}" "${REMOTE_DRAIN_STATUS}" \
    "${VIEWER_RUNTIME_STATE}" "${VIEWER_RUNTIME_VER}" "${VIEWER_LOCAL_BOTS}" \
    "${REMOTE_SSH_STATUS}" "${REMOTE_ORCA_IDE_VER}" "${REMOTE_ORCAD_VER}" "${REMOTE_BIND_16768}" "${REMOTE_SERVICE_STATE}" \
    "${REMOTE_SEALED_STATUS}" "${REMOTE_SEALED_SHA}" "${REMOTE_DOCKER_COUNT}" \
    "${REMOTE_CLAUDE_VER}" "${REMOTE_CODEX_VER}" "${REMOTE_AGY_VER}" "${REMOTE_UV_VER}" "${REMOTE_MISE_VER}" \
    "${REMOTE_RUFF_VER}" "${REMOTE_TY_VER}" "${REMOTE_NODE_VER}" "${REMOTE_PYTHON_VER}" \
    "${HARD_FAILURES_CSV}" "${HOLD_REASONS_CSV}" <<'PY'
import json, sys
a = sys.argv[1:]
def split_csv(s):
    return [x for x in s.split(",") if x]
out = {
    "schema_version": "mac.upgrade-preflight.v1",
    "timestamp_utc": a[0],
    "mode": a[1],
    "relaunch_gate": a[2],
    "window": {"status": a[3], "detail": a[4]},
    "mac_broker_ports_zero": {"status": a[5], "detail": a[6]},
    "mac": {
        "orca_app": a[7], "orca_cli": a[8], "antigravity_app": a[9], "agy_cli": a[10],
        "claude": a[11], "codex": a[12], "gh": a[13], "uv": a[14], "mise": a[15],
        "ruff": a[16], "ty": a[17], "node": a[18], "npm": a[19], "python3": a[20],
        "skills_dry_run": {"status": a[21], "plan_digest": a[22]},
        "runtime": {"state": a[23], "version": a[24], "active_chats": int(a[25]), "active_workers": int(a[26]), "drain_status": a[27]},
    },
    "remote_peer": {
        "orca_runtime": {"state": a[28], "version": a[29], "active_chats": int(a[30]), "drain_status": a[31]},
        "ssh_status": a[35], "orca_ide": a[36], "orcad_version": a[37], "bind_16768": a[38],
        "orca_serve_service": a[39], "sealed_file_status": a[40], "sealed_file_sha256": a[41],
        "docker_running_containers": a[42],
        "claude": a[43], "codex": a[44], "agy": a[45], "uv": a[46], "mise": a[47],
        "ruff": a[48], "ty": a[49], "node": a[50], "python3": a[51],
    },
    "viewer": {
        "orca_runtime": {"state": a[32], "version": a[33], "local_bots": int(a[34])},
    },
    "hard_failures": split_csv(a[52]),
    "hold_reasons": split_csv(a[53]),
}
print(json.dumps(out, indent=2))
PY
else
  printf '=== 3-PLANE ORCA / CLI / LAYER-A PRE-RELAUNCH PREFLIGHT (%s) ===\n' "${NOW_UTC}"
  printf 'Mode:                 %s (strictly read-only; 0 restarts, 0 secrets read)\n' "${MODE}"
  printf 'Window Guardrail:     %s — %s\n' "${WINDOW_STATUS}" "${WINDOW_DETAIL}"
  printf 'MAC_BROKER_PORTS=0:   %s — %s\n' "${MAC_BROKER_STATUS}" "${MAC_BROKER_DETAIL}"
  printf 'Mac Skills Dry-Run:   %s (planDigest=%s; %s)\n' "${MAC_SKILLS_STATUS}" "${MAC_SKILLS_DIGEST:-none}" "${MAC_SKILLS_SUMMARY:-none}"
  printf '\n--- Mac Local Versions ---\n'
  printf '  Orca.app / CLI:     %s / %s\n' "${MAC_ORCA_APP_VER}" "${MAC_ORCA_CLI_VER}"
  printf '  Antigravity / agy:  %s / %s\n' "${MAC_AGY_APP_VER}" "${MAC_AGY_CLI_VER}"
  printf '  claude / codex:     %s | %s\n' "${MAC_CLAUDE_VER}" "${MAC_CODEX_VER}"
  printf '  gh / uv / mise:     %s | %s | %s\n' "${MAC_GH_VER}" "${MAC_UV_VER}" "${MAC_MISE_VER}"
  printf '  ruff / ty:          %s | %s\n' "${MAC_RUFF_VER}" "${MAC_TY_VER}"
  printf '  node / npm / py3:   %s | %s | %s\n' "${MAC_NODE_VER}" "${MAC_NPM_VER}" "${MAC_PYTHON_VER}"
  printf '  Mac Drain State:    %s (runtime=%s v%s, active_chats=%s, active_workers=%s)\n' \
    "${MAC_DRAIN_STATUS}" "${MAC_RUNTIME_STATE}" "${MAC_RUNTIME_VER}" "${MAC_ACTIVE_CHATS}" "${MAC_ACTIVE_WORKERS}"
  printf '\n--- Remote Peer (%s) & Viewer (%s) ---\n' "${REMOTE_ORCA_ENV:-unconfigured}" "${VIEWER_ORCA_ENV:-unconfigured}"
  printf '  Remote Runtime:     %s (v%s, drain=%s, active_chats=%s)\n' \
    "${REMOTE_RUNTIME_STATE}" "${REMOTE_RUNTIME_VER}" "${REMOTE_DRAIN_STATUS}" "${REMOTE_ACTIVE_CHATS}"
  printf '  Remote SSH Probe:   %s (orca-ide=%s, orcad=%s, bind=%s, service=%s, docker_up=%s)\n' \
    "${REMOTE_SSH_STATUS}" "${REMOTE_ORCA_IDE_VER}" "${REMOTE_ORCAD_VER}" "${REMOTE_BIND_16768}" "${REMOTE_SERVICE_STATE}" "${REMOTE_DOCKER_COUNT}"
  printf '  Remote CLIs:        claude=%s | codex=%s | agy=%s | uv=%s | mise=%s | ruff=%s | ty=%s | node=%s | py3=%s\n' \
    "${REMOTE_CLAUDE_VER}" "${REMOTE_CODEX_VER}" "${REMOTE_AGY_VER}" "${REMOTE_UV_VER}" "${REMOTE_MISE_VER}" "${REMOTE_RUFF_VER}" "${REMOTE_TY_VER}" "${REMOTE_NODE_VER}" "${REMOTE_PYTHON_VER}"
  printf '  Remote Sealed File: %s (%s)\n' "${REMOTE_SEALED_STATUS}" "${REMOTE_SEALED_SHA}"
  printf '  Viewer Runtime:     %s (v%s, local_bots=%s [Option A requires 0])\n' \
    "${VIEWER_RUNTIME_STATE}" "${VIEWER_RUNTIME_VER}" "${VIEWER_LOCAL_BOTS}"
  printf '\n=== RELAUNCH GATE VERDICT: %s ===\n' "${RELAUNCH_GATE}"
  if [[ -n "${HARD_FAILURES_CSV}" ]]; then
    printf 'Hard Failures:        %s\n' "${HARD_FAILURES_CSV}"
  fi
  if [[ -n "${HOLD_REASONS_CSV}" ]]; then
    printf 'Hold Blockers:        %s\n' "${HOLD_REASONS_CSV}"
  fi
fi

if [[ "${#HARD_FAILURES[@]}" -gt 0 ]]; then
  exit 1
fi
if [[ "${MODE}" == "strict" && "${RELAUNCH_GATE}" != "GO" ]]; then
  exit 2
fi
exit 0
