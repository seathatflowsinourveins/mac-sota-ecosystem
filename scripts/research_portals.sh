#!/usr/bin/env bash
# Mac-native loopback research convergence portals manager (M3).
# Strictly 127.0.0.1 loopback-only, Bash 3.2+ compatible, PID-file managed under
# ~/.local/state/mac-sota/portals/, with CONVERGENCE_PORT_OFFSET (default 200):
#   zensical :8210 | mlflow :5250 | optuna :8280 | inspect :7775 | marimo :2918
# Fail-closed (exit 78) on macOS AirPlay ports (5000, 7000) or broker ports (MAC_BROKER_PORTS=0).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

CONVERGENCE_PORT_OFFSET="${CONVERGENCE_PORT_OFFSET:-200}"
MAC_BROKER_PORTS="${MAC_BROKER_PORTS:-0}"
STATE_ROOT="${MAC_SOTA_STATE_DIR:-${HOME}/.local/state/mac-sota}"
PORTAL_STATE_DIR="${STATE_ROOT}/portals"
RESEARCH_DATA_DIR="${STATE_ROOT}/research-data"

ACTION=""
DRY_RUN="0"
SERVICES="zensical mlflow optuna inspect marimo"

usage() {
  cat <<'EOF'
Usage: scripts/research_portals.sh [up|down|status] [--dry-run] [--offset <N>]

Mac-native loopback research portals (strictly 127.0.0.1; AirPlay & broker ports forbidden):
  Default offset (CONVERGENCE_PORT_OFFSET=200):
    zensical : 8210   (8010 + offset)
    mlflow   : 5250   (5050 + offset)
    optuna   : 8280   (8080 + offset)
    inspect  : 7775   (7575 + offset)
    marimo   : 2918   (AirPlay-safe loopback default; retired 2718/2719 refused)

Optional per-service overrides:
  MAC_ZENSICAL_PORT, MAC_MLFLOW_PORT, MAC_OPTUNA_PORT, MAC_INSPECT_PORT, MAC_MARIMO_PORT
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    up|down|status)
      ACTION="$1"
      shift
      ;;
    --dry-run)
      DRY_RUN="1"
      shift
      ;;
    --offset)
      [ $# -ge 2 ] || { echo "error: --offset requires an integer" >&2; exit 2; }
      CONVERGENCE_PORT_OFFSET="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument '$1'" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -z "${ACTION}" ]; then
  if [ "${DRY_RUN}" = "1" ]; then
    ACTION="up"
  else
    ACTION="status"
  fi
fi

validate_offset() {
  case "${CONVERGENCE_PORT_OFFSET}" in
    ""|*[^0-9]*)
      echo "error: CONVERGENCE_PORT_OFFSET must be a non-negative integer (got '${CONVERGENCE_PORT_OFFSET}')" >&2
      exit 78
      ;;
  esac
  case "${CONVERGENCE_PORT_OFFSET}" in
    0?*)
      echo "error: CONVERGENCE_PORT_OFFSET must not have leading zeros (got '${CONVERGENCE_PORT_OFFSET}')" >&2
      exit 78
      ;;
  esac
  if [ "${CONVERGENCE_PORT_OFFSET}" -gt 56000 ]; then
    echo "error: CONVERGENCE_PORT_OFFSET=${CONVERGENCE_PORT_OFFSET} exceeds safe port range (<= 56000)" >&2
    exit 78
  fi
}

port_for_service() {
  local svc="$1"
  case "${svc}" in
    zensical) echo "${MAC_ZENSICAL_PORT:-$((8010 + CONVERGENCE_PORT_OFFSET))}" ;;
    mlflow)   echo "${MAC_MLFLOW_PORT:-$((5050 + CONVERGENCE_PORT_OFFSET))}" ;;
    optuna)   echo "${MAC_OPTUNA_PORT:-$((8080 + CONVERGENCE_PORT_OFFSET))}" ;;
    inspect)  echo "${MAC_INSPECT_PORT:-$((7575 + CONVERGENCE_PORT_OFFSET))}" ;;
    marimo)
      if [ -n "${MAC_MARIMO_PORT:-}" ]; then
        echo "${MAC_MARIMO_PORT}"
      else
        local mport=$((2718 + CONVERGENCE_PORT_OFFSET))
        case "${mport}" in
          2718|2719) mport=$((mport + 200)) ;;
        esac
        echo "${mport}"
      fi
      ;;
    *)
      echo "error: unknown service '${svc}'" >&2
      exit 2
      ;;
  esac
}

validate_ports_fail_closed() {
  if [ "${MAC_BROKER_PORTS}" != "0" ]; then
    echo "FAIL-CLOSED: MAC_BROKER_PORTS must be 0 on Mac (got '${MAC_BROKER_PORTS}')" >&2
    exit 78
  fi

  local seen_ports=" "
  local svc port
  for svc in ${SERVICES}; do
    port="$(port_for_service "${svc}")"
    case "${port}" in
      ""|*[^0-9]*)
        echo "FAIL-CLOSED: invalid port '${port}' for service ${svc}" >&2
        exit 78
        ;;
      0?*)
        echo "FAIL-CLOSED: port '${port}' for ${svc} must not have leading zeros" >&2
        exit 78
        ;;
    esac
    if [ "${port}" -lt 1024 ] || [ "${port}" -gt 65535 ]; then
      echo "FAIL-CLOSED: port ${port} for ${svc} outside unprivileged range 1024..65535" >&2
      exit 78
    fi
    case "${port}" in
      5000|7000)
        echo "FAIL-CLOSED: refusing to bind ${svc} on macOS AirPlay/ControlCenter port ${port}" >&2
        exit 78
        ;;
      4001|4002|7496|7497|8796|8798|9223)
        echo "FAIL-CLOSED: refusing to bind ${svc} on forbidden broker/CDP port ${port} (MAC_BROKER_PORTS=0)" >&2
        exit 78
        ;;
      9981|9870|9876|13316|9877|57120|57110)
        echo "FAIL-CLOSED: refusing to bind ${svc} on reserved creative studio port ${port} (ADR-0006)" >&2
        exit 78
        ;;
      2718|2719)
        echo "FAIL-CLOSED: refusing to bind ${svc} on retired legacy Marimo port ${port}" >&2
        exit 78
        ;;
    esac
    case "${seen_ports}" in
      *" ${port} "*)
        echo "FAIL-CLOSED: duplicate port ${port} computed for ${svc}" >&2
        exit 78
        ;;
    esac
    seen_ports="${seen_ports}${port} "
  done
}

check_host_broker_ports_closed() {
  local os_name
  os_name="$(uname -s)"
  # On the stationary Noesis broker host during Linux CI/dry-run validation, skip live host scan only on --dry-run.
  if [ "${DRY_RUN}" = "1" ] && [ "${os_name}" != "Darwin" ] && [ -d "/mnt/z/noesis" ]; then
    return 0
  fi

  local probe_path="${PATH}:/usr/sbin:/sbin"
  local lsof_bin="" ss_bin="" raw_out="" probe_rc=0
  lsof_bin="$(PATH="${probe_path}" command -v lsof 2>/dev/null || true)"
  ss_bin="$(PATH="${probe_path}" command -v ss 2>/dev/null || true)"

  if [ -n "${lsof_bin}" ]; then
    set +e
    raw_out="$("${lsof_bin}" -nP -iTCP -sTCP:LISTEN 2>&1)"
    probe_rc=$?
    set -e
    if [ "${probe_rc}" -gt 1 ] || { [ "${probe_rc}" -eq 1 ] && [ -n "${raw_out}" ]; }; then
      echo "FAIL-CLOSED: MAC_BROKER_PORTS=0 probe failed (lsof exit=${probe_rc})" >&2
      exit 78
    fi
  elif [ -n "${ss_bin}" ]; then
    set +e
    raw_out="$("${ss_bin}" -lntH 2>&1)"
    probe_rc=$?
    set -e
    if [ "${probe_rc}" -ne 0 ]; then
      echo "FAIL-CLOSED: MAC_BROKER_PORTS=0 probe failed (ss exit=${probe_rc})" >&2
      exit 78
    fi
  else
    echo "FAIL-CLOSED: neither lsof nor ss available to verify MAC_BROKER_PORTS=0" >&2
    exit 78
  fi

  local bport
  for bport in 4001 4002 7496 7497 8796 8798 9223; do
    if grep -Eq "[:.]${bport}([[:space:]]|$)" <<< "${raw_out}"; then
      echo "FAIL-CLOSED: MAC_BROKER_PORTS=0 violated — active TCP listener on broker/CDP port ${bport}" >&2
      exit 78
    fi
  done
}

is_pid_alive() {
  local pid="$1"
  [ -n "${pid}" ] && kill -0 "${pid}" >/dev/null 2>&1
}

is_owned_service_pid() {
  local svc="$1"
  local pid="$2"
  is_pid_alive "${pid}" || return 1
  local cmdline
  cmdline="$(ps -p "${pid}" -o args= 2>/dev/null || true)"
  case "${svc}" in
    zensical) grep -Eq 'zensical[[:space:]].*serve' <<< "${cmdline}" ;;
    mlflow)   grep -Eq 'mlflow[[:space:]].*server' <<< "${cmdline}" ;;
    optuna)   grep -Eq 'optuna-dashboard' <<< "${cmdline}" ;;
    inspect)  grep -Eq 'inspect[[:space:]].*view' <<< "${cmdline}" ;;
    marimo)   grep -Eq 'marimo[[:space:]].*run' <<< "${cmdline}" ;;
    *) return 1 ;;
  esac
}

is_loopback_port_open() {
  local port="$1"
  local py_bin=""
  for py_cand in "${REPO_ROOT}/.venv/bin/python3" /opt/homebrew/bin/python3 /usr/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "${py_cand}" ] && [ -x "${py_cand}" ] && "${py_cand}" -c 'import socket' >/dev/null 2>&1 </dev/null; then
      py_bin="${py_cand}"
      break
    fi
  done
  if [ -n "${py_bin}" ]; then
    "${py_bin}" - "${port}" <<'PY' >/dev/null 2>&1
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.25)
try:
    s.connect(("127.0.0.1", int(sys.argv[1])))
    sys.exit(0)
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
    return $?
  fi
  return 1
}

is_pid_tree_listening_on_port() {
  local root_pid="$1"
  local port="$2"
  local lsof_bin=""
  if command -v lsof >/dev/null 2>&1; then
    lsof_bin="$(command -v lsof)"
  elif [ -x /usr/sbin/lsof ]; then
    lsof_bin="/usr/sbin/lsof"
  elif [ -x /usr/bin/lsof ]; then
    lsof_bin="/usr/bin/lsof"
  fi
  [ -n "${lsof_bin}" ] || return 0
  local tree_pids
  tree_pids="$(ps -eo pid=,ppid= 2>/dev/null | awk -v root="${root_pid}" '
    { ppid[$1]=$2; children[$2]=children[$2]" "$1 }
    END {
      q[1]=root; head=1; tail=1; seen[root]=1
      while (head <= tail) {
        p=q[head++]; out=(out ? out","p : p)
        n=split(children[p], arr, " ")
        for (i=1; i<=n; i++) {
          if (arr[i] != "" && !seen[arr[i]]) { seen[arr[i]]=1; q[++tail]=arr[i] }
        }
      }
      print out
    }')"
  [ -n "${tree_pids}" ] || tree_pids="${root_pid}"
  "${lsof_bin}" -nP -a -p "${tree_pids}" -iTCP:"${port}" -sTCP:LISTEN >/dev/null 2>&1
}

start_service() {
  local svc="$1"
  local port="$2"
  local pid_file="${PORTAL_STATE_DIR}/${svc}.pid"
  local log_file="${PORTAL_STATE_DIR}/${svc}.log"

  if [ -f "${pid_file}" ]; then
    local existing_pid
    existing_pid="$(cat "${pid_file}" 2>/dev/null || true)"
    if is_owned_service_pid "${svc}" "${existing_pid}"; then
      if ! is_pid_tree_listening_on_port "${existing_pid}" "${port}"; then
        printf 'FAIL: %-10s already running (pid=%s) but not listening on expected port 127.0.0.1:%s; preserving pidfile (wait if warming or run down first)\n' "${svc}" "${existing_pid}" "${port}" >&2
        return 1
      fi
      printf '  %-10s already running (pid=%s url=http://127.0.0.1:%s)\n' "${svc}" "${existing_pid}" "${port}"
      return 0
    else
      rm -f "${pid_file}"
    fi
  fi

  if is_loopback_port_open "${port}"; then
    printf 'FAIL: %-10s refused to start — 127.0.0.1:%s is already bound by another process\n' "${svc}" "${port}" >&2
    return 1
  fi

  mkdir -p "${PORTAL_STATE_DIR}" "${RESEARCH_DATA_DIR}/mlflow" "${RESEARCH_DATA_DIR}/inspect-logs" "${RESEARCH_DATA_DIR}/marimo"

  local marimo_app="${RESEARCH_DATA_DIR}/marimo/workbench.py"
  if [ "${svc}" = "marimo" ]; then
    if [ ! -f "${marimo_app}" ]; then
      cat > "${marimo_app}" <<'PY'
import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    mo.md("# Mac SOTA Research Workbench (Loopback-Only)")
    return (mo,)


if __name__ == "__main__":
    app.run()
PY
    fi
  fi

  # Use ';' after cd (never '&&') so '&' backgrounds uv directly and '$!' is the service PID, not a wrapper subshell.
  case "${svc}" in
    zensical)
      (cd "${REPO_ROOT}" || exit 1; nohup uv run --no-sync zensical serve --dev-addr "127.0.0.1:${port}" >"${log_file}" 2>&1 </dev/null & echo $! >"${pid_file}")
      ;;
    mlflow)
      (cd "${REPO_ROOT}" || exit 1; nohup uv run --no-sync mlflow server \
        --backend-store-uri "sqlite:///${RESEARCH_DATA_DIR}/mlflow/mlflow.db" \
        --default-artifact-root "${RESEARCH_DATA_DIR}/mlflow/artifacts" \
        --host 127.0.0.1 --port "${port}" --workers 1 >"${log_file}" 2>&1 </dev/null & echo $! >"${pid_file}")
      ;;
    optuna)
      (cd "${REPO_ROOT}" || exit 1; nohup uv run --no-sync optuna-dashboard \
        "sqlite:///${RESEARCH_DATA_DIR}/mlflow/optuna.db" \
        --host 127.0.0.1 --port "${port}" >"${log_file}" 2>&1 </dev/null & echo $! >"${pid_file}")
      ;;
    inspect)
      (cd "${REPO_ROOT}" || exit 1; nohup uv run --no-sync inspect view start \
        --host 127.0.0.1 --port "${port}" \
        --log-dir "${RESEARCH_DATA_DIR}/inspect-logs" >"${log_file}" 2>&1 </dev/null & echo $! >"${pid_file}")
      ;;
    marimo)
      # Passwordless loopback-only workbench per owner directive (strictly --host 127.0.0.1).
      (cd "${REPO_ROOT}" || exit 1; nohup uv run --no-sync marimo -q run "${marimo_app}" \
        --host 127.0.0.1 --port "${port}" --headless --no-token >"${log_file}" 2>&1 </dev/null & echo $! >"${pid_file}")
      ;;
  esac

  local pid
  pid="$(cat "${pid_file}" 2>/dev/null || true)"
  local tries=0
  local ready="0"
  while [ "${tries}" -lt 25 ]; do
    if ! is_pid_alive "${pid}"; then
      printf 'FAIL: %-10s exited prematurely (pid=%s); recent log (%s):\n' "${svc}" "${pid}" "${log_file}" >&2
      tail -n 20 "${log_file}" >&2 || true
      rm -f "${pid_file}"
      return 1
    fi
    if is_loopback_port_open "${port}"; then
      ready="1"
      break
    fi
    sleep 0.2
    tries=$((tries + 1))
  done

  if ! is_pid_alive "${pid}"; then
    printf 'FAIL: %-10s exited prematurely (pid=%s); recent log (%s):\n' "${svc}" "${pid}" "${log_file}" >&2
    tail -n 20 "${log_file}" >&2 || true
    rm -f "${pid_file}"
    return 1
  fi

  if [ "${ready}" = "1" ]; then
    printf '  %-10s started (pid=%s url=http://127.0.0.1:%s ready=true)\n' "${svc}" "${pid}" "${port}"
  else
    printf '  %-10s started (pid=%s url=http://127.0.0.1:%s ready=warming)\n' "${svc}" "${pid}" "${port}"
  fi
}

stop_service() {
  local svc="$1"
  local pid_file="${PORTAL_STATE_DIR}/${svc}.pid"
  if [ ! -f "${pid_file}" ]; then
    printf '  %-10s stopped (no pidfile)\n' "${svc}"
    return 0
  fi
  local pid
  pid="$(cat "${pid_file}" 2>/dev/null || true)"
  if is_owned_service_pid "${svc}" "${pid}"; then
    kill "${pid}" >/dev/null 2>&1 || true
    printf '  %-10s stopped (pid=%s)\n' "${svc}" "${pid}"
  elif is_pid_alive "${pid}"; then
    printf '  %-10s stale pidfile cleaned (pid=%s belongs to unrelated process; not killed)\n' "${svc}" "${pid}"
  else
    printf '  %-10s stale pidfile cleaned (pid=%s)\n' "${svc}" "${pid}"
  fi
  rm -f "${pid_file}"
}

status_service() {
  local svc="$1"
  local port="$2"
  local pid_file="${PORTAL_STATE_DIR}/${svc}.pid"
  local state="stopped"
  local pid="none"
  if [ -f "${pid_file}" ]; then
    pid="$(cat "${pid_file}" 2>/dev/null || true)"
    if is_owned_service_pid "${svc}" "${pid}"; then
      state="running"
    else
      state="stale"
    fi
  fi
  printf '  %-10s state=%-8s pid=%-8s url=http://127.0.0.1:%s\n' "${svc}" "${state}" "${pid}" "${port}"
}

validate_offset
if [ "${MAC_BROKER_PORTS}" != "0" ]; then
  echo "FAIL-CLOSED: MAC_BROKER_PORTS must be 0 on Mac (got '${MAC_BROKER_PORTS}')" >&2
  exit 78
fi
if [ "${ACTION}" != "down" ]; then
  validate_ports_fail_closed
fi
if [ "${ACTION}" = "up" ] || [ "${DRY_RUN}" = "1" ]; then
  check_host_broker_ports_closed
fi

if [ "${DRY_RUN}" = "1" ]; then
  printf '[DRY-RUN] Mac Research Portals Plan (action=%s, bind=127.0.0.1, offset=%s, MAC_BROKER_PORTS=0)\n' \
    "${ACTION}" "${CONVERGENCE_PORT_OFFSET}"
  for svc in ${SERVICES}; do
    printf '  %-10s http://127.0.0.1:%s  pidfile=%s/%s.pid\n' \
      "${svc}" "$(port_for_service "${svc}")" "${PORTAL_STATE_DIR}" "${svc}"
  done
  printf '[DRY-RUN-OK]\n'
  exit 0
fi

case "${ACTION}" in
  up)
    started_count=0
    failed_count=0
    for svc in ${SERVICES}; do
      if start_service "${svc}" "$(port_for_service "${svc}")"; then
        started_count=$((started_count + 1))
      else
        failed_count=$((failed_count + 1))
      fi
    done
    printf '[SUMMARY] research_portals up: started=%d failed=%d\n' "${started_count}" "${failed_count}"
    [ "${failed_count}" -eq 0 ] || exit 1
    ;;
  down)
    for svc in ${SERVICES}; do
      stop_service "${svc}"
    done
    ;;
  status)
    printf 'Mac Research Portals Status (offset=%s, bind=127.0.0.1, MAC_BROKER_PORTS=0)\n' "${CONVERGENCE_PORT_OFFSET}"
    for svc in ${SERVICES}; do
      status_service "${svc}" "$(port_for_service "${svc}")"
    done
    ;;
esac
