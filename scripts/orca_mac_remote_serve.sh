#!/usr/bin/env bash
# Hardened native macOS Orca v1.4.281 remote server helper (Direction 2: Noesis/MASTER -> Mac).
# 100% upstream Orca primitives — zero custom plist templates or wrappers:
#   - Persistent desktop-login service: native `orca serve service install` (writes profile LaunchAgent
#     with internal `--supervise --no-pairing` and upstream SuccessfulExit=false crash-brake).
#   - Headless SSH (no macOS GUI login): native foreground `ORCA_SERVE_RUNTIME=orcad orca serve ...`.
# Distinct host name (`orca host name --name Mac-SOTA`), least-privilege (no `--grant-desktop-control`
# on service install), Bash 3.2+ and Linux portable, fail-closed (exit 78) on invalid/unsafe inputs.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ACTION="plan"
MODE="native-service"
HOST_NAME="${MAC_ORCA_HOST_NAME:-Mac-SOTA}"
ORCA_PORT="${MAC_ORCA_PORT:-6768}"
BIND_IP="${MAC_TAILSCALE_IP:-}"
PAIRING_HOST="${MAC_TAILSCALE_HOST:-}"
RUNTIME_MODE="${MAC_ORCA_SERVE_RUNTIME:-electron}"
GRANT_DESKTOP_CONTROL="false"
DRY_RUN="false"

usage() {
  cat <<'EOF'
Usage: scripts/orca_mac_remote_serve.sh [plan|headless-cmd|install|status] [options]

Configure or inspect the hardened native macOS Orca v1.4.281 remote server so stationary
Noesis-WSL-SOTA / MASTER can dispatch supervised tasks to Mac (`--on Mac-SOTA`) strictly
over private Tailscale WireGuard (`--refuse-public`, zero custom LaunchAgent plists).

Actions:
  plan          Print validated native `orca host name --name` + `orca serve service install` plan (default)
  headless-cmd  Print validated foreground `ORCA_SERVE_RUNTIME=orcad orca serve ...` command for headless SSH
  install       Apply distinct host name and run native `orca serve service install` (macOS GUI login required)
  status        Read-only non-secret JSON status of host name, auth state, and serve service (fail-closed exit 1)

Options:
  --dry-run                         Side-effect-free preview (never mutates Orca, launchd, or disk)
  --mode native-service|headless-ssh
                                    native-service (default; macOS GUI LaunchAgent via `orca serve service install`)
                                    or headless-ssh (foreground `ORCA_SERVE_RUNTIME=orcad orca serve`)
  --host-name <name>                Distinct Orca host name (default: Mac-SOTA; reserves Noesis/Noesis-WSL-*)
  --port <port>                     Orca server TCP port (default: 6768)
  --bind <ip>                       Tailscale IPv4 (100.64.0.0/10) or 127.0.0.1 (live install verifies `tailscale ip -4`)
  --pairing-address <host>          Tailscale MagicDNS host (*.ts.net) or Tailscale IP (no port/scheme/whitespace)
  --runtime electron|orcad          electron (default; GUI login + in-app updater) or orcad (headless SSH only)
  --grant-desktop-control           Refused on managed service install (grant only interactively via `orca pair --grant-desktop-control`)
  -h, --help                        Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

fail_closed() {
  printf 'FAIL-CLOSED: %s\n' "$*" >&2
  exit 78
}

resolve_python() {
  local cand
  for cand in \
    "${PYTHON_BIN:-}" \
    "${REPO_ROOT}/.venv/bin/python3" \
    "${REPO_ROOT}/.venv/bin/python" \
    /opt/homebrew/bin/python3 \
    /usr/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import ipaddress, json' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  die "Python 3.11+ with stdlib ipaddress/json required"
}

if [ $# -gt 0 ]; then
  case "$1" in
    plan|headless-cmd|install|status)
      ACTION="$1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --*)
      ;;
    *)
      fail_closed "unsupported action '$1' (expected plan, headless-cmd, install, or status; custom plist rendering is retired in favor of native 'orca serve service install')"
      ;;
  esac
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    --mode)
      [ $# -ge 2 ] || fail_closed "--mode requires native-service|headless-ssh"
      MODE="$2"
      shift 2
      ;;
    --host-name)
      [ $# -ge 2 ] || fail_closed "--host-name requires a value"
      HOST_NAME="$2"
      shift 2
      ;;
    --port)
      [ $# -ge 2 ] || fail_closed "--port requires a port number"
      ORCA_PORT="$2"
      shift 2
      ;;
    --bind)
      [ $# -ge 2 ] || fail_closed "--bind requires a Tailscale or loopback IP"
      BIND_IP="$2"
      shift 2
      ;;
    --pairing-address)
      [ $# -ge 2 ] || fail_closed "--pairing-address requires a tailnet hostname or IP"
      PAIRING_HOST="$2"
      shift 2
      ;;
    --runtime)
      [ $# -ge 2 ] || fail_closed "--runtime requires electron|orcad"
      RUNTIME_MODE="$2"
      shift 2
      ;;
    --grant-desktop-control)
      GRANT_DESKTOP_CONTROL="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail_closed "unsupported option '$1' (run with --help for native Orca v1.4.281 options)"
      ;;
  esac
done

PYTHON_BIN="$(resolve_python)"

if [ "${ACTION}" = "headless-cmd" ]; then
  MODE="headless-ssh"
  RUNTIME_MODE="orcad"
fi

resolve_live_tailscale_ipv4() {
  local ts_bin ts_out
  ts_bin="$(command -v tailscale 2>/dev/null || true)"
  if [ -z "${ts_bin}" ]; then
    fail_closed "tailscale CLI not found; live install requires 'tailscale ip -4' to verify a host-owned Tailscale IPv4 (or pass --bind 127.0.0.1)"
  fi
  ts_out="$("${ts_bin}" ip -4 2>/dev/null | head -n 1 | tr -d '\r' || true)"
  if [ -z "${ts_out}" ]; then
    fail_closed "'tailscale ip -4' returned no IPv4 address; bring Tailscale up before installing"
  fi
  printf '%s' "${ts_out}"
}

BIND_IS_SAMPLE="false"
PAIRING_IS_SAMPLE="false"

prepare_and_validate_inputs() {
  local is_preview="0"
  if [ "${DRY_RUN}" = "true" ] || [ "${ACTION}" = "plan" ] || [ "${ACTION}" = "headless-cmd" ]; then
    is_preview="1"
  fi

  if [ "${MODE}" = "native-service" ] && [ "${RUNTIME_MODE}" = "orcad" ]; then
    fail_closed "native 'orca serve service install' persists only PATH and ORCA_USER_DATA_PATH and bootstraps macOS gui/<uid> (so --runtime orcad cannot persist into LaunchAgent); for headless SSH with no desktop login, run 'scripts/orca_mac_remote_serve.sh headless-cmd' to obtain the foreground 'ORCA_SERVE_RUNTIME=orcad orca serve --supervise --no-pairing ...' command"
  fi

  if [ "${MODE}" = "headless-ssh" ] && [ "${ACTION}" = "install" ]; then
    fail_closed "'install' provisions a native macOS GUI LaunchAgent and does not support --mode headless-ssh; use 'headless-cmd' to launch foreground 'ORCA_SERVE_RUNTIME=orcad orca serve ...' over SSH"
  fi

  if [ "${GRANT_DESKTOP_CONTROL}" = "true" ]; then
    if [ "${MODE}" = "native-service" ] || [ "${ACTION}" = "install" ]; then
      fail_closed "--grant-desktop-control is not supported by 'orca serve service install' and stays OFF by default; grant desktop control only interactively per paired client via 'orca pair --address <HOST>:<PORT> --grant-desktop-control' (or foreground 'headless-cmd --grant-desktop-control')"
    fi
  fi

  if [ -z "${BIND_IP}" ]; then
    if [ "${is_preview}" = "1" ]; then
      BIND_IP="100.64.0.10"
      BIND_IS_SAMPLE="true"
    else
      BIND_IP="$(resolve_live_tailscale_ipv4)"
    fi
  fi

  if [ -z "${PAIRING_HOST}" ]; then
    if [ "${is_preview}" = "1" ]; then
      PAIRING_HOST="mac-sota.example.ts.net"
      PAIRING_IS_SAMPLE="true"
    else
      fail_closed "live install requires --pairing-address <mac>.<tailnet>.ts.net (or MAC_TAILSCALE_HOST)"
    fi
  fi

  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${is_preview}" <<'PY'
import ipaddress
import re
import sys

mode, host_name, port_s, bind_ip, pairing_host, runtime_mode, is_preview = sys.argv[1:8]

forbidden_ports = {
    4001, 4002, 7496, 7497, 8796, 8798, 9223,
    5000, 7000,
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
}
reserved_peer_names = {"noesis", "noesis-wsl-sota", "noesis-wsl-gui"}

def fail_closed(msg: str) -> None:
    print(f"FAIL-CLOSED: {msg}", file=sys.stderr)
    sys.exit(78)

for label, raw in (
    ("--mode", mode),
    ("--host-name", host_name),
    ("--port", port_s),
    ("--bind", bind_ip),
    ("--pairing-address", pairing_host),
    ("--runtime", runtime_mode),
):
    if raw != raw.strip() or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        fail_closed(f"{label} must not contain leading, trailing, or embedded whitespace: {raw!r}")

if mode not in ("native-service", "headless-ssh"):
    fail_closed(f"unsupported --mode {mode!r} (expected native-service or headless-ssh)")

if runtime_mode not in ("electron", "orcad"):
    fail_closed(f"unsupported --runtime {runtime_mode!r} (expected electron or orcad)")

if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,62}", host_name):
    fail_closed(f"invalid --host-name {host_name!r}")

if host_name.lower() in reserved_peer_names:
    fail_closed(
        f"--host-name {host_name!r} collides with reserved Noesis peer hostname; use a distinct name such as 'Mac-SOTA'"
    )

if not re.fullmatch(r"[1-9][0-9]*", port_s):
    fail_closed(f"invalid --port {port_s!r} (expected integer 1024..65535)")
port = int(port_s)
if port < 1024 or port > 65535:
    fail_closed(f"--port {port} must be an unprivileged port in 1024..65535")
if port in forbidden_ports:
    fail_closed(f"--port {port} is a forbidden broker/CDP/AirPlay/studio port")

try:
    ip_obj = ipaddress.ip_address(bind_ip)
except ValueError:
    fail_closed(f"--bind {bind_ip!r} must be a literal IPv4 address (127.0.0.1 or Tailscale 100.64.0.0/10)")

if not isinstance(ip_obj, ipaddress.IPv4Address):
    fail_closed(f"--bind {bind_ip!r} must be IPv4 loopback or Tailscale CGNAT (100.64.0.0/10)")

tailscale_cgnat = ipaddress.IPv4Network("100.64.0.0/10")
if str(ip_obj) != "127.0.0.1" and ip_obj not in tailscale_cgnat:
    fail_closed(
        f"--bind {bind_ip!r} refused; only 127.0.0.1 or Tailscale CGNAT 100.64.0.0/10 allowed (never wildcard or public IPs)"
    )

norm_pair = pairing_host.lower()
if not norm_pair or any(ch in ":/@?#" for ch in norm_pair):
    fail_closed(f"invalid --pairing-address host {pairing_host!r} (pass hostname or Tailscale IP without port/scheme)")

pair_ok = False
try:
    pair_ip = ipaddress.ip_address(norm_pair)
    if isinstance(pair_ip, ipaddress.IPv4Address) and (str(pair_ip) == "127.0.0.1" or pair_ip in tailscale_cgnat):
        pair_ok = True
except ValueError:
    hostname_re = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
    if hostname_re.match(norm_pair) and norm_pair.endswith(".ts.net") and len(norm_pair) > len(".ts.net"):
        is_placeholder = norm_pair.endswith(".example.ts.net")
        if is_placeholder and is_preview != "1":
            fail_closed(
                f"placeholder --pairing-address {pairing_host!r} refused for live install; set MAC_TAILSCALE_HOST=<mac>.<tailnet>.ts.net"
            )
        pair_ok = True

if not pair_ok:
    fail_closed(
        f"--pairing-address {pairing_host!r} refused; must be a *.ts.net MagicDNS hostname, Tailscale 100.64.0.0/10 IP, or 127.0.0.1"
    )
PY

  # For live install with a Tailscale IP, verify the bind IP belongs to this host.
  if [ "${is_preview}" = "0" ] && [ "${BIND_IP}" != "127.0.0.1" ]; then
    local live_ts_ip
    live_ts_ip="$(resolve_live_tailscale_ipv4)"
    if [ "${BIND_IP}" != "${live_ts_ip}" ]; then
      fail_closed "--bind ${BIND_IP} does not match this host's live 'tailscale ip -4' (${live_ts_ip})"
    fi
  fi
}

cmd_plan() {
  prepare_and_validate_inputs
  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${GRANT_DESKTOP_CONTROL}" "${DRY_RUN}" "${BIND_IS_SAMPLE}" "${PAIRING_IS_SAMPLE}" <<'PY'
import json
import shlex
import sys

(
    mode,
    host_name,
    port,
    bind_ip,
    pair_host,
    runtime_mode,
    grant_dc,
    dry_run,
    bind_is_sample,
    pair_is_sample,
) = sys.argv[1:11]

pair_endpoint = f"{pair_host}:{port}"
host_name_argv = ["orca", "host", "name", "--name", host_name]
service_install_argv = [
    "orca", "serve", "service", "install",
    "--port", port,
    "--bind", bind_ip,
    "--pairing-address", pair_endpoint,
    "--refuse-public",
]
service_dry_run_argv = [*service_install_argv, "--dry-run"]
headless_serve_argv = [
    "env", "ORCA_SERVE_RUNTIME=orcad",
    "orca", "serve",
    "--supervise",
    "--no-pairing",
    "--port", port,
    "--bind", bind_ip,
    "--pairing-address", pair_endpoint,
    "--refuse-public",
]
if grant_dc == "true":
    headless_serve_argv.append("--grant-desktop-control")

doc = {
    "schema_version": "mac.orca-remote-serve-plan.v2",
    "mode": mode,
    "dry_run": dry_run == "true",
    "host_name": host_name,
    "bind": bind_ip,
    "bind_is_sample_placeholder": bind_is_sample == "true",
    "port": int(port),
    "pairing_address": pair_endpoint,
    "pairing_address_is_sample_placeholder": pair_is_sample == "true",
    "runtime_mode": runtime_mode,
    "refuse_public": True,
    "supervise": True,
    "no_pairing_in_logs": True,
    "grant_desktop_control": grant_dc == "true",
    "argv": {
        "set_distinct_host_name": host_name_argv,
        "preview_native_launchagent": service_dry_run_argv,
        "install_native_launchagent": service_install_argv,
        "headless_ssh_serve": headless_serve_argv,
    },
    "commands": {
        "set_distinct_host_name": shlex.join(host_name_argv),
        "preview_native_launchagent": shlex.join(service_dry_run_argv),
        "install_native_launchagent": shlex.join(service_install_argv),
        "headless_ssh_serve": shlex.join(headless_serve_argv),
        "manual_pair_for_noesis": f"orca pair --address {shlex.quote(pair_endpoint)}",
        "register_on_noesis_wsl": f"orca environment add --name {shlex.quote(host_name)} --pairing-code '<PASTE_ORCA_PAIR_CODE>'",
        "dispatch_from_noesis": f"orca orchestration worker-start --on {shlex.quote(host_name)} --worktree new-top-level --repo id:<macRepoId> --agent claude --spec-file /tmp/task.md --json",
    },
    "notes": {
        "native_launchagent": (
            "Pure upstream `orca serve service install` writes the profile-scoped LaunchAgent with internal "
            "`--supervise --no-pairing` and SuccessfulExit=false crash-brake (requires macOS GUI login domain gui/<uid>)."
        ),
        "headless_ssh_orcad": (
            "Over headless SSH with no desktop login, run the foreground `ORCA_SERVE_RUNTIME=orcad orca serve ...` command "
            "(Node runtime without in-app updater)."
        ),
        "desktop_control_least_privilege": (
            "Desktop control is OFF by default; grant only interactively per client via `orca pair --address <HOST>:<PORT> --grant-desktop-control`."
        ),
        "secret_hygiene": "Never run `orca pair` in CI or commit pairing URLs; pair interactively at cutover.",
    },
}
print(json.dumps(doc, indent=2))
PY
}

cmd_headless_cmd() {
  prepare_and_validate_inputs
  "${PYTHON_BIN}" - \
    "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" "${GRANT_DESKTOP_CONTROL}" <<'PY'
import shlex
import sys

port, bind_ip, pair_host, grant_dc = sys.argv[1:5]
argv = [
    "env", "ORCA_SERVE_RUNTIME=orcad",
    "orca", "serve",
    "--supervise",
    "--no-pairing",
    "--port", port,
    "--bind", bind_ip,
    "--pairing-address", f"{pair_host}:{port}",
    "--refuse-public",
]
if grant_dc == "true":
    argv.append("--grant-desktop-control")
print(shlex.join(argv))
PY
}

cmd_install() {
  prepare_and_validate_inputs
  if [ "${DRY_RUN}" = "true" ]; then
    cmd_plan
    return 0
  fi
  [ "$(uname -s)" = "Darwin" ] || fail_closed "live install is macOS-only (requires macOS GUI LaunchAgent domain gui/<uid>; use --dry-run or headless-cmd on non-Darwin hosts)"
  command -v orca >/dev/null 2>&1 || fail_closed "orca CLI not found on PATH; install Orca v1.4.281 Desktop first"

  orca host name --name "${HOST_NAME}"
  orca serve service install \
    --port "${ORCA_PORT}" \
    --bind "${BIND_IP}" \
    --pairing-address "${PAIRING_HOST}:${ORCA_PORT}" \
    --refuse-public

  printf 'Installed native Mac Orca LaunchAgent (host=%s, bind=%s:%s, --refuse-public; internal --supervise --no-pairing).\n' \
    "${HOST_NAME}" "${BIND_IP}" "${ORCA_PORT}"
  printf 'Next (interactive, never log token): orca pair --address %s:%s\n' "${PAIRING_HOST}" "${ORCA_PORT}"
}

cmd_status() {
  if ! command -v orca >/dev/null 2>&1; then
    printf '{"orca_cli_present":false,"ok":false,"reason":"orca_cli_missing"}\n'
    return 1
  fi

  local host_raw="" auth_raw="" svc_raw=""
  local host_rc=0 auth_rc=0 svc_rc=0

  set +e
  host_raw="$(orca host name --json 2>/dev/null)"
  host_rc=$?
  auth_raw="$(orca auth status --json 2>/dev/null)"
  auth_rc=$?
  svc_raw="$(orca serve service status --json 2>/dev/null)"
  svc_rc=$?
  set -e

  "${PYTHON_BIN}" - \
    "${host_rc}" "${host_raw}" "${auth_rc}" "${auth_raw}" "${svc_rc}" "${svc_raw}" <<'PY'
import json
import sys

host_rc, host_raw, auth_rc, auth_raw, svc_rc, svc_raw = sys.argv[1:7]

def parse_probe(rc_s: str, raw: str):
    rc = int(rc_s)
    if rc != 0 or not raw.strip():
        return False, None
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError:
        return False, None
    if not isinstance(doc, dict) or doc.get("ok") is False:
        return False, doc
    return True, doc

host_ok, host_doc = parse_probe(host_rc, host_raw)
auth_ok, auth_doc = parse_probe(auth_rc, auth_raw)
svc_ok, svc_doc = parse_probe(svc_rc, svc_raw)

host_res = (host_doc or {}).get("result") if isinstance(host_doc, dict) else None
auth_res = (auth_doc or {}).get("result") if isinstance(auth_doc, dict) else None
svc_res = (svc_doc or {}).get("result") if isinstance(svc_doc, dict) else None

machine_name = host_res.get("machineName") if isinstance(host_res, dict) else None
platform = host_res.get("platform") if isinstance(host_res, dict) else None

auth_state = auth_res.get("state") if isinstance(auth_res, dict) else None
storage = auth_res.get("storage") if isinstance(auth_res, dict) else None
storage_kind = storage.get("kind") if isinstance(storage, dict) else None

svc_verdict = svc_res.get("verdict") if isinstance(svc_res, dict) else None
svc_installed = svc_res.get("installed") if isinstance(svc_res, dict) else None
svc_manager = svc_res.get("manager") if isinstance(svc_res, dict) else None
svc_name = svc_res.get("name") if isinstance(svc_res, dict) else None

failures = []
if not host_ok or not isinstance(machine_name, str) or not machine_name:
    failures.append("host_name_probe_failed")
if not auth_ok or not isinstance(auth_state, str) or not auth_state:
    failures.append("auth_status_probe_failed")
if not svc_ok or not isinstance(svc_verdict, str) or not svc_verdict:
    failures.append("serve_service_status_probe_failed")
elif svc_verdict == "unverifiable":
    failures.append("serve_service_status_unverifiable")

ok = len(failures) == 0
out = {
    "orca_cli_present": True,
    "ok": ok,
    "host_name": machine_name if host_ok else "unavailable",
    "platform": platform if host_ok else "unavailable",
    "auth_state": auth_state if auth_ok else "unavailable",
    "auth_storage_kind": storage_kind if auth_ok else "unavailable",
    "serve_service": {
        "installed": svc_installed if svc_ok else None,
        "manager": svc_manager if svc_ok else None,
        "name": svc_name if svc_ok else None,
        "verdict": svc_verdict if svc_ok else "unavailable",
    },
    "failures": failures,
}
print(json.dumps(out, indent=2))
sys.exit(0 if ok else 1)
PY
}

case "${ACTION}" in
  plan) cmd_plan ;;
  headless-cmd) cmd_headless_cmd ;;
  install) cmd_install ;;
  status) cmd_status ;;
  *) fail_closed "unknown action: ${ACTION}" ;;
esac
