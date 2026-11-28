#!/usr/bin/env bash
# Dual-machine Mac -> Noesis remote dispatch, portal tunnel, offline mirror, and plugin installer CLI.
# Strictly zero hardcoded user home paths or private tailnet IDs; macOS Bash 3.2+ and Linux portable;
# fail-closed on broker ports (MAC_BROKER_PORTS=0) and isolates jobs in NOESIS_WORKSPACES_ROOT (<job-id>)
# without modifying tracked working files inside NOESIS_REPO_ROOT (/mnt/z/noesis).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NOESIS_SSH_HOST="${NOESIS_SSH_HOST:-noesis}"
NOESIS_PORTAL_HOST="${NOESIS_PORTAL_HOST:-noesis-portals}"
NOESIS_TAILSCALE_HOST="${NOESIS_TAILSCALE_HOST:-noesis.example.ts.net}"
NOESIS_SSH_PORT="${NOESIS_SSH_PORT:-2222}"
NOESIS_ORCA_PORT="${NOESIS_ORCA_PORT:-6768}"
NOESIS_REPO_ROOT="${NOESIS_REPO_ROOT:-/mnt/z/noesis}"
NOESIS_WORKSPACES_ROOT="${NOESIS_WORKSPACES_ROOT:-/mnt/z/workspaces}"
NOESIS_MANIFESTS_ROOT="${NOESIS_MANIFESTS_ROOT:-/mnt/z/sota-data/manifests}"
PROBE_TIMEOUT_SECS="${NOESIS_PROBE_TIMEOUT_SECS:-1.5}"

MIRROR_DIR="${NOESIS_OFFLINE_MIRROR_DIR:-${HOME}/.cache/noesis-offline-mirror}"
QUEUE_DIR="${NOESIS_QUEUE_DIR:-${HOME}/.local/state/noesis-queue}"
PENDING_QUEUE="${QUEUE_DIR}/pending_jobs.jsonl"
FLUSHED_QUEUE="${QUEUE_DIR}/flushed_jobs.jsonl"
TUNNEL_CTL="${HOME}/.ssh/cm-noesis-portals.sock"

usage() {
  cat <<'EOF'
Usage: scripts/noesis_dispatch.sh <command> [options]

Environment:
  NOESIS_TAILSCALE_HOST   Private tailnet FQDN (default placeholder: noesis.example.ts.net)
  NOESIS_SSH_HOST         SSH config alias (default: noesis)

Commands:
  probe                                   Fast (<=1.5s) Tailscale TCP/HTTPS reachability probe (JSON)
  run-job --id <id> --cmd <shell-cmd>     Sleep-proof systemd-run --user job in isolated /mnt/z/workspaces/<id>
          [--base-ref origin/main] [--memory-high 16G] [--memory-max 24G] [--cpu-quota 800%] [--readonly]
  tmux-job --id <id> --cmd <shell-cmd>    Detached tmux job in isolated /mnt/z/workspaces/<id>
           [--base-ref origin/main] [--readonly]
  portal-tunnel start|stop|status         Manage SSH LocalForward tunnel (1420,8000,6900,4213,2718; zero broker ports)
  sync-mirror                             Read-only mirror of Noesis manifests & tearsheets to ~/.cache/noesis-offline-mirror/
  queue-add --id <id> --cmd <shell-cmd>   Append offline job intent to ~/.local/state/noesis-queue/pending_jobs.jsonl
            [--kind systemd|tmux] [--base-ref origin/main] [--readonly]
  queue-list                              List pending queued jobs
  queue-flush [--confirm]                 Dry-run preview by default; pass --confirm to dispatch pending jobs once online
  install-plugin                          Install plugins/noesis-remote-bridge into ~/.gemini/config/plugins/ with $HOME paths
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

validate_job_id() {
  local id="$1"
  case "${id}" in
    ""|-*|.*|*[^a-zA-Z0-9._-]*)
      die "invalid --id '${id}' (allowed: ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$)"
      ;;
  esac
  if [ "${#id}" -gt 64 ]; then
    die "invalid --id '${id}' (max length 64)"
  fi
}

utc_now() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

resolve_python() {
  local cand
  for cand in "${PYTHON_BIN:-}" /usr/bin/python3 /opt/homebrew/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import json' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  die "no usable python3 interpreter found"
}

PYTHON_BIN="$(resolve_python)"

assert_zero_mac_broker_ports() {
  local port
  for port in 4001 4002 7496 7497 8796 8798 9223; do
    if command -v lsof >/dev/null 2>&1; then
      if lsof -nP -iTCP:"${port}" -sTCP:LISTEN >/dev/null 2>&1; then
        die "MAC_BROKER_PORTS=0 invariant violated: local TCP listener detected on forbidden broker port ${port}"
      fi
    fi
  done
}

cmd_probe() {
  local probe_json
  probe_json="$("${PYTHON_BIN}" - \
    "${NOESIS_TAILSCALE_HOST}" "${NOESIS_SSH_PORT}" "${NOESIS_ORCA_PORT}" \
    "${PROBE_TIMEOUT_SECS}" "$(utc_now)" "${MIRROR_DIR}" <<'PY'
import concurrent.futures
import json
import pathlib
import socket
import subprocess
import sys

host, ssh_port_s, orca_port_s, timeout_s, checked_at, mirror_dir = sys.argv[1:7]
ssh_port = int(ssh_port_s)
orca_port = int(orca_port_s)
timeout = max(0.2, float(timeout_s))

norm_host = host.strip().lower()
is_placeholder = norm_host == "noesis.example.ts.net" or norm_host.endswith(".example.ts.net")
is_allowed_host = (
    (norm_host.endswith(".ts.net") and len(norm_host) > len(".ts.net") and not is_placeholder)
    or norm_host in ("127.0.0.1", "localhost")
)

if not is_allowed_host:
    doc = {
        "online": False,
        "reason": "unconfigured_placeholder_host" if is_placeholder else "refused_non_tailnet_host",
        "host": host,
        "checked_at_utc": checked_at,
        "probe_timeout_secs": timeout,
        "ssh": {"port": ssh_port, "reachable": False},
        "orca_server": {"port": orca_port, "reachable": False},
        "https_portals": {"caddy_8793": "000", "xerj_9200": "000", "omniroute_20128": "000"},
        "offline_mirror_present": pathlib.Path(mirror_dir).is_dir(),
        "offline_mirror_dir": mirror_dir,
    }
    print(json.dumps(doc, indent=2))
    sys.exit(0)

def tcp_check(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()

def https_code(url: str) -> str:
    try:
        proc = subprocess.run(
            [
                "curl",
                "-sS",
                "--connect-timeout",
                f"{min(1.0, timeout):.2f}",
                "--max-time",
                f"{timeout:.2f}",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 0.5,
            check=False,
        )
        code = proc.stdout.strip()
        return code if code.isdigit() and len(code) == 3 else "000"
    except Exception:
        return "000"

with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
    f_ssh = pool.submit(tcp_check, ssh_port)
    f_orca = pool.submit(tcp_check, orca_port)
    f_caddy = pool.submit(https_code, f"https://{host}:8793/")
    f_xerj = pool.submit(https_code, f"https://{host}:9200/")
    f_omni = pool.submit(https_code, f"https://{host}:20128/api/health")

    ssh_ok = f_ssh.result()
    orca_ok = f_orca.result()
    caddy = f_caddy.result()
    xerj = f_xerj.result()
    omni = f_omni.result()

online = ssh_ok or orca_ok or (caddy == "200")
doc = {
    "online": online,
    "host": host,
    "checked_at_utc": checked_at,
    "probe_timeout_secs": timeout,
    "ssh": {"port": ssh_port, "reachable": ssh_ok},
    "orca_server": {"port": orca_port, "reachable": orca_ok},
    "https_portals": {
        "caddy_8793": caddy,
        "xerj_9200": xerj,
        "omniroute_20128": omni,
    },
    "offline_mirror_present": pathlib.Path(mirror_dir).is_dir(),
    "offline_mirror_dir": mirror_dir,
}
print(json.dumps(doc, indent=2))
PY
)"
  printf '%s\n' "${probe_json}"
  "${PYTHON_BIN}" -c 'import json, sys; sys.exit(0 if json.loads(sys.argv[1])["online"] else 1)' "${probe_json}"
}

remote_prepare_worktree_cmd() {
  local job_id="$1"
  local base_ref="$2"
  local readonly_flag="$3"
  local norm_repo="${NOESIS_REPO_ROOT%/}"
  local norm_ws="${NOESIS_WORKSPACES_ROOT%/}"
  if [ "${norm_ws}" = "${norm_repo}" ] || [ "${norm_ws#"${norm_repo}/"}" != "${norm_ws}" ]; then
    die "NOESIS_WORKSPACES_ROOT (${norm_ws}) must not equal or reside inside NOESIS_REPO_ROOT (${norm_repo})"
  fi
  local wt_dir="${norm_ws}/${job_id}"
  local fetch_cmd
  case "${base_ref}" in
    origin/*)
      local remote_branch="${base_ref#origin/}"
      fetch_cmd="$(printf 'git -C %q fetch origin %q --quiet' "${NOESIS_REPO_ROOT}" "${remote_branch}")"
      ;;
    *)
      fetch_cmd="$(printf 'git -C %q fetch origin --quiet' "${NOESIS_REPO_ROOT}")"
      ;;
  esac
  if [ "${readonly_flag}" = "1" ]; then
    printf '%s && if [ -d %q ]; then git -C %q checkout --detach --force %q --quiet; else git -C %q worktree add --detach %q %q; fi' \
      "${fetch_cmd}" "${wt_dir}" "${wt_dir}" "${base_ref}" "${NOESIS_REPO_ROOT}" "${wt_dir}" "${base_ref}"
  else
    local branch="mac-dispatch/${job_id}"
    printf '%s && if [ -d %q ]; then echo "error: worktree %s already exists; pass a unique --id" >&2; exit 1; fi && git -C %q worktree add -B %q %q %q' \
      "${fetch_cmd}" "${wt_dir}" "${wt_dir}" "${NOESIS_REPO_ROOT}" "${branch}" "${wt_dir}" "${base_ref}"
  fi
}

cmd_run_job() {
  local job_id="" job_cmd="" base_ref="origin/main" mem_high="16G" mem_max="24G" cpu_quota="800%" readonly_flag="0"
  while [ $# -gt 0 ]; do
    case "$1" in
      --id) job_id="$2"; shift 2 ;;
      --cmd) job_cmd="$2"; shift 2 ;;
      --base-ref) base_ref="$2"; shift 2 ;;
      --memory-high) mem_high="$2"; shift 2 ;;
      --memory-max) mem_max="$2"; shift 2 ;;
      --cpu-quota) cpu_quota="$2"; shift 2 ;;
      --readonly) readonly_flag="1"; shift ;;
      *) die "unknown run-job option: $1" ;;
    esac
  done
  [ -n "${job_id}" ] || die "run-job requires --id"
  [ -n "${job_cmd}" ] || die "run-job requires --cmd"
  validate_job_id "${job_id}"

  local wt_dir="${NOESIS_WORKSPACES_ROOT}/${job_id}"
  local log_dir="${NOESIS_MANIFESTS_ROOT}/jobs"
  local log_file="${log_dir}/${job_id}.log"
  local unit="tier0-job-${job_id}"
  local prep_cmd
  prep_cmd="$(remote_prepare_worktree_cmd "${job_id}" "${base_ref}" "${readonly_flag}")"

  local inner_script
  # shellcheck disable=SC2016 # $HOME intentionally expands on the remote Noesis WSL2 shell
  inner_script="$(printf 'export PATH="$HOME/noesis/.venv/bin:$HOME/.local/share/mise/shims:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" UV_PROJECT_ENVIRONMENT="$HOME/noesis/.venv" FNOX_AGE_KEY_FILE="$HOME/.config/fnox/age.txt" TIER0_DATA_ROOT="/mnt/z/sota-data" MLFLOW_TRACKING_URI="http://127.0.0.1:5000" XERJ_URL="http://127.0.0.1:9200" PYTHONDONTWRITEBYTECODE=1 NOESIS_JOB_READONLY=%q; %s' "${readonly_flag}" "${job_cmd}")"

  local remote_cmd
  remote_cmd="$(printf 'set -euo pipefail; mkdir -p %q %q; %s; systemd-run --user --unit=%q --working-directory=%q -p MemoryHigh=%q -p MemoryMax=%q -p CPUQuota=%q -p Nice=10 -p StandardOutput=append:%q -p StandardError=inherit -- bash -lc %q; systemctl --user show %q --property=Id,ActiveState,SubState,MainPID' \
    "${NOESIS_WORKSPACES_ROOT}" "${log_dir}" "${prep_cmd}" "${unit}" "${wt_dir}" \
    "${mem_high}" "${mem_max}" "${cpu_quota}" "${log_file}" "${inner_script}" "${unit}")"

  ssh -n -o BatchMode=yes "${NOESIS_SSH_HOST}" "${remote_cmd}"
}

cmd_tmux_job() {
  local job_id="" job_cmd="" base_ref="origin/main" readonly_flag="0"
  while [ $# -gt 0 ]; do
    case "$1" in
      --id) job_id="$2"; shift 2 ;;
      --cmd) job_cmd="$2"; shift 2 ;;
      --base-ref) base_ref="$2"; shift 2 ;;
      --readonly) readonly_flag="1"; shift ;;
      *) die "unknown tmux-job option: $1" ;;
    esac
  done
  [ -n "${job_id}" ] || die "tmux-job requires --id"
  [ -n "${job_cmd}" ] || die "tmux-job requires --cmd"
  validate_job_id "${job_id}"

  local wt_dir="${NOESIS_WORKSPACES_ROOT}/${job_id}"
  local log_dir="${NOESIS_MANIFESTS_ROOT}/jobs"
  local done_file="${log_dir}/${job_id}.tmux.done"
  local sess="job-${job_id}"
  local prep_cmd
  prep_cmd="$(remote_prepare_worktree_cmd "${job_id}" "${base_ref}" "${readonly_flag}")"

  local inner_script
  # shellcheck disable=SC2016 # $HOME and $rc intentionally expand on the remote Noesis WSL2 shell
  inner_script="$(printf 'export PATH="$HOME/noesis/.venv/bin:$HOME/.local/share/mise/shims:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" UV_PROJECT_ENVIRONMENT="$HOME/noesis/.venv" FNOX_AGE_KEY_FILE="$HOME/.config/fnox/age.txt" TIER0_DATA_ROOT="/mnt/z/sota-data" MLFLOW_TRACKING_URI="http://127.0.0.1:5000" XERJ_URL="http://127.0.0.1:9200" PYTHONDONTWRITEBYTECODE=1 NOESIS_JOB_READONLY=%q; set +e; %s; rc=$?; printf "exit_code=%%s finished_utc=%%s\n" "$rc" "$(date -u +%%Y-%%m-%%dT%%H:%%M:%%SZ)" > %q; exit "$rc"' "${readonly_flag}" "${job_cmd}" "${done_file}")"

  local remote_cmd
  remote_cmd="$(printf 'set -euo pipefail; mkdir -p %q %q; %s; if tmux has-session -t %q 2>/dev/null; then echo "tmux session %s already exists" >&2; exit 1; fi; tmux new-session -d -s %q -c %q "bash -lc %q"; echo "started tmux session=%s worktree=%s"' \
    "${NOESIS_WORKSPACES_ROOT}" "${log_dir}" "${prep_cmd}" "${sess}" "${sess}" "${sess}" "${wt_dir}" "${inner_script}" "${sess}" "${wt_dir}")"

  ssh -n -o BatchMode=yes "${NOESIS_SSH_HOST}" "${remote_cmd}"
}

cmd_portal_tunnel() {
  local action="${1:-status}"
  case "${action}" in
    start)
      assert_zero_mac_broker_ports
      mkdir -p "${HOME}/.ssh"
      if ssh -S "${TUNNEL_CTL}" -O check "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        printf 'portal-tunnel already active (%s)\n' "${TUNNEL_CTL}"
        return 0
      fi
      ssh -M -S "${TUNNEL_CTL}" -fN -o BatchMode=yes "${NOESIS_PORTAL_HOST}"
      printf 'portal-tunnel started: http://127.0.0.1:{1420,8000,6900,4213,2718}\n'
      ;;
    stop)
      if ssh -S "${TUNNEL_CTL}" -O check "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        ssh -S "${TUNNEL_CTL}" -O exit "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1 || true
        printf 'portal-tunnel stopped\n'
      else
        printf 'portal-tunnel not running\n'
      fi
      ;;
    status)
      if ssh -S "${TUNNEL_CTL}" -O check "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        printf 'portal-tunnel=active control=%s ports=1420,8000,6900,4213,2718\n' "${TUNNEL_CTL}"
      else
        printf 'portal-tunnel=stopped\n'
        return 1
      fi
      ;;
    *)
      die "portal-tunnel expects start|stop|status"
      ;;
  esac
}

cmd_sync_mirror() {
  mkdir -p "${MIRROR_DIR}/manifests" "${MIRROR_DIR}/tearsheets"
  if command -v rsync >/dev/null 2>&1; then
    rsync -az --timeout=10 \
      --include='*.json' --include='*.md' --exclude='*' \
      "${NOESIS_SSH_HOST}:${NOESIS_MANIFESTS_ROOT}/" "${MIRROR_DIR}/manifests/"
    rsync -az --timeout=10 \
      --include='*.html' --exclude='*' \
      "${NOESIS_SSH_HOST}:${NOESIS_MANIFESTS_ROOT}/tearsheets/" "${MIRROR_DIR}/tearsheets/" || true
  else
    scp -q -o BatchMode=yes -o ConnectTimeout=5 \
      "${NOESIS_SSH_HOST}:${NOESIS_MANIFESTS_ROOT}/*.json" "${MIRROR_DIR}/manifests/"
  fi
  printf '{"synced_at_utc":"%s","source":"%s:%s","mirror_dir":"%s"}\n' \
    "$(utc_now)" "${NOESIS_SSH_HOST}" "${NOESIS_MANIFESTS_ROOT}" "${MIRROR_DIR}" \
    > "${MIRROR_DIR}/mirror_receipt.json"
  cat "${MIRROR_DIR}/mirror_receipt.json"
}

cmd_queue_add() {
  local job_id="" job_cmd="" kind="systemd" base_ref="origin/main" readonly_flag="0"
  while [ $# -gt 0 ]; do
    case "$1" in
      --id) job_id="$2"; shift 2 ;;
      --cmd) job_cmd="$2"; shift 2 ;;
      --kind) kind="$2"; shift 2 ;;
      --base-ref) base_ref="$2"; shift 2 ;;
      --readonly) readonly_flag="1"; shift ;;
      *) die "unknown queue-add option: $1" ;;
    esac
  done
  [ -n "${job_id}" ] || die "queue-add requires --id"
  [ -n "${job_cmd}" ] || die "queue-add requires --cmd"
  if [ "${kind}" != "systemd" ] && [ "${kind}" != "tmux" ]; then
    die "--kind must be systemd or tmux"
  fi
  validate_job_id "${job_id}"

  mkdir -p "${QUEUE_DIR}"
  local lock_file="${QUEUE_DIR}/.queue.lock"
  "${PYTHON_BIN}" - "${lock_file}" "${PENDING_QUEUE}" "${job_id}" "${kind}" "${base_ref}" "${readonly_flag}" "${job_cmd}" "$(utc_now)" <<'PY'
import fcntl, json, sys
lock_path, qpath, jid, kind, base_ref, ro, cmd, ts = sys.argv[1:9]
rec = {
    "id": jid,
    "kind": kind,
    "base_ref": base_ref,
    "readonly": ro == "1",
    "cmd": cmd,
    "queued_at_utc": ts,
    "status": "pending",
}
with open(lock_path, "a+", encoding="utf-8") as lfh:
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        with open(qpath, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, allow_nan=False) + "\n")
            f.flush()
    finally:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
print(json.dumps(rec, indent=2))
PY
}

cmd_queue_list() {
  if [ ! -s "${PENDING_QUEUE}" ]; then
    printf '[]\n'
    return 0
  fi
  "${PYTHON_BIN}" - "${PENDING_QUEUE}" <<'PY'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
print(json.dumps(rows, indent=2))
PY
}

cmd_queue_flush() {
  local confirm="0"
  while [ $# -gt 0 ]; do
    case "$1" in
      --confirm) confirm="1"; shift ;;
      *) die "unknown queue-flush option: $1" ;;
    esac
  done
  if [ ! -s "${PENDING_QUEUE}" ]; then
    printf 'No pending jobs in %s\n' "${PENDING_QUEUE}"
    return 0
  fi
  if [ "${confirm}" != "1" ]; then
    printf 'DRY-RUN preview (pass --confirm to explicitly dispatch queued jobs to Noesis):\n'
    cmd_queue_list
    return 0
  fi
  cmd_probe >/dev/null || die "Noesis is offline; refusing queue-flush"

  mkdir -p "${QUEUE_DIR}"
  local lock_file="${QUEUE_DIR}/.queue.lock"
  local snap_file tmp_remaining snap_count
  snap_file="$(mktemp "${QUEUE_DIR}/inflight.XXXXXX")"
  tmp_remaining="$(mktemp "${QUEUE_DIR}/remaining.XXXXXX")"

  # Atomically snapshot the first N pending lines under LOCK_EX so concurrent queue-add never blocks or loses jobs.
  snap_count="$("${PYTHON_BIN}" - "${lock_file}" "${PENDING_QUEUE}" "${snap_file}" <<'PY'
import fcntl, pathlib, sys
lock_path, pending_p, snap_p = sys.argv[1:4]
with open(lock_path, "a+", encoding="utf-8") as lfh:
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        p = pathlib.Path(pending_p)
        lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        pathlib.Path(snap_p).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        print(len(lines))
    finally:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
PY
)"

  local line jid kind base_ref ro cmd
  while IFS= read -r line <&3 || [ -n "${line}" ]; do
    [ -n "${line}" ] || continue
    jid="$("${PYTHON_BIN}" -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "${line}" </dev/null)"
    kind="$("${PYTHON_BIN}" -c 'import json,sys; print(json.loads(sys.argv[1])["kind"])' "${line}" </dev/null)"
    base_ref="$("${PYTHON_BIN}" -c 'import json,sys; print(json.loads(sys.argv[1])["base_ref"])' "${line}" </dev/null)"
    ro="$("${PYTHON_BIN}" -c 'import json,sys; print("1" if json.loads(sys.argv[1]).get("readonly") else "0")' "${line}" </dev/null)"
    cmd="$("${PYTHON_BIN}" -c 'import json,sys; print(json.loads(sys.argv[1])["cmd"])' "${line}" </dev/null)"

    local args=(--id "${jid}" --cmd "${cmd}" --base-ref "${base_ref}")
    if [ "${ro}" = "1" ]; then
      args+=(--readonly)
    fi

    if [ "${kind}" = "tmux" ]; then
      if cmd_tmux_job "${args[@]}" </dev/null; then
        printf '%s\n' "${line}" >> "${FLUSHED_QUEUE}"
      else
        printf '%s\n' "${line}" >> "${tmp_remaining}"
      fi
    else
      if cmd_run_job "${args[@]}" </dev/null; then
        printf '%s\n' "${line}" >> "${FLUSHED_QUEUE}"
      else
        printf '%s\n' "${line}" >> "${tmp_remaining}"
      fi
    fi
  done 3< "${snap_file}"

  # Atomically replace only the snapped prefix [0:snap_count] with failed retries while preserving any
  # lines concurrently appended by `queue-add` during the flush.
  "${PYTHON_BIN}" - "${lock_file}" "${PENDING_QUEUE}" "${tmp_remaining}" "${snap_count}" <<'PY'
import fcntl, os, pathlib, sys
lock_path, pending_p, rem_p, snap_n_s = sys.argv[1:5]
snap_n = int(snap_n_s)
with open(lock_path, "a+", encoding="utf-8") as lfh:
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        p = pathlib.Path(pending_p)
        current_lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        newly_added = current_lines[snap_n:]
        rem_lines = pathlib.Path(rem_p).read_text(encoding="utf-8").splitlines()
        merged = [ln for ln in (rem_lines + newly_added) if ln.strip()]
        tmp_out = p.parent / f".{p.name}.atomic.tmp"
        tmp_out.write_text("\n".join(merged) + ("\n" if merged else ""), encoding="utf-8")
        os.replace(tmp_out, p)
    finally:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
PY
  rm -f "${snap_file}" "${tmp_remaining}"
  printf 'queue-flush complete; remaining pending jobs:\n'
  cmd_queue_list
}

cmd_install_plugin() {
  local src="${REPO_ROOT}/plugins/noesis-remote-bridge"
  local dst="${TARGET_PLUGINS_DIR:-${HOME}/.gemini/config/plugins}/noesis-remote-bridge"
  [ -d "${src}" ] || die "plugin source missing: ${src}"

  mkdir -p "${dst}/assets" "${dst}/bin" "${dst}/rules" "${dst}/skills/noesis-orca-dispatch"
  cp "${src}/plugin.json" "${dst}/plugin.json"
  cp "${src}/assets/logo.svg" "${dst}/assets/logo.svg"
  cp "${src}/rules/AGENTS.md" "${dst}/rules/AGENTS.md"
  cp "${src}/skills/noesis-orca-dispatch/SKILL.md" "${dst}/skills/noesis-orca-dispatch/SKILL.md"
  cp "${src}/bin/launch_noesis_xerj.sh" "${dst}/bin/launch_noesis_xerj.sh"
  chmod +x "${dst}/bin/launch_noesis_xerj.sh"

  # Render exact absolute $HOME launcher path required by macOS GUI apps, plus NOESIS_TAILSCALE_HOST.
  "${PYTHON_BIN}" - "${src}/mcp_config.json" "${dst}/mcp_config.json" "${dst}/bin/launch_noesis_xerj.sh" "${NOESIS_TAILSCALE_HOST}" <<'PY'
import json, sys
src_p, dst_p, launcher, ts_host = sys.argv[1:5]
doc = json.load(open(src_p, encoding="utf-8"))
srv = doc["mcpServers"]["noesis-xerj"]
srv["command"] = launcher
srv.setdefault("env", {})["NOESIS_TAILSCALE_HOST"] = ts_host
with open(dst_p, "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=2)
    f.write("\n")
PY

  printf 'Installed noesis-remote-bridge to %s (disabled by default; enable via customization://noesis-remote-bridge)\n' "${dst}"
  case "${NOESIS_TAILSCALE_HOST}" in
    noesis.example.ts.net|*.example.ts.net)
      printf 'WARN: NOESIS_TAILSCALE_HOST is still placeholder (%s); set NOESIS_TAILSCALE_HOST=noesis.<your-tailnet>.ts.net and re-run install-plugin before enabling.\n' "${NOESIS_TAILSCALE_HOST}" >&2
      ;;
  esac
  if command -v agy >/dev/null 2>&1; then
    agy plugin validate --strict --json "${dst}"
  fi
}

main() {
  local subcmd="${1:-help}"
  if [ $# -gt 0 ]; then
    shift
  fi
  case "${subcmd}" in
    probe) cmd_probe "$@" ;;
    run-job) cmd_run_job "$@" ;;
    tmux-job) cmd_tmux_job "$@" ;;
    portal-tunnel) cmd_portal_tunnel "$@" ;;
    sync-mirror) cmd_sync_mirror "$@" ;;
    queue-add) cmd_queue_add "$@" ;;
    queue-list) cmd_queue_list "$@" ;;
    queue-flush) cmd_queue_flush "$@" ;;
    install-plugin) cmd_install_plugin "$@" ;;
    -h|--help|help) usage ;;
    *) die "unknown command '${subcmd}' (run with --help)" ;;
  esac
}

main "$@"
