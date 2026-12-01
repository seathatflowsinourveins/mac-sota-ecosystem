#!/usr/bin/env bash
# Hardened native macOS Orca v1.4.281 remote server setup & LaunchAgent renderer (Direction 2: Noesis/MASTER -> Mac).
# Pure upstream Orca (`orca serve --supervise --no-pairing --refuse-public`), zero custom proxies/tunnels,
# least-privilege (--grant-desktop-control OFF by default), distinct host name (`Mac-SOTA`),
# Bash 3.2+ and Linux portable, fail-closed (exit 78) on wildcard/public/broker/AirPlay/studio endpoints.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PLIST_TEMPLATE="${REPO_ROOT}/templates/org.orca.serve.mac.plist.template"

ACTION="plan"
MODE="native-service"
HOST_NAME="${MAC_ORCA_HOST_NAME:-Mac-SOTA}"
ORCA_PORT="${MAC_ORCA_PORT:-6768}"
BIND_IP="${MAC_TAILSCALE_IP:-100.64.0.10}"
PAIRING_HOST="${MAC_TAILSCALE_HOST:-mac-sota.example.ts.net}"
RUNTIME_MODE="${MAC_ORCA_SERVE_RUNTIME:-electron}"
ORCA_BIN="${MAC_ORCA_BIN:-/Applications/Orca.app/Contents/Resources/bin/orca}"
GRANT_DESKTOP_CONTROL="false"
OUTPUT_PATH=""
DRY_RUN="false"

usage() {
  cat <<'EOF'
Usage: scripts/orca_mac_remote_serve.sh [plan|render|install|status] [options]

Configure or validate the hardened native macOS Orca v1.4.281 server so stationary
Noesis-WSL-SOTA / MASTER can dispatch supervised tasks to Mac (`--on Mac-SOTA`)
strictly over private Tailscale WireGuard (`--supervise --no-pairing --refuse-public`).

Actions:
  plan      Print validated native `orca host name` + `orca serve service install` plan (default)
  render    Render & XML-validate `templates/org.orca.serve.mac.plist.template` to `--output <path>`
  install   Apply host name and install per-user macOS LaunchAgent (`native-service` or `plist`)
  status    Read-only non-secret status of local Orca host name, auth state, and serve service

Options:
  --dry-run                         Print plan/JSON without mutating launchd or Orca state
  --mode native-service|plist       LaunchAgent install mode (default: native-service via `orca serve service install`)
  --host-name <name>                Distinct Orca host name (default: Mac-SOTA; avoids Noesis collision)
  --port <port>                     Orca server TCP port (default: 6768)
  --bind <ip>                       Tailscale IPv4 (100.64.0.0/10) or 127.0.0.1 (refuses 0.0.0.0 / public IPs)
  --pairing-address <host>          Tailscale MagicDNS host (*.ts.net) or Tailscale IP (no port)
  --runtime electron|orcad          electron (macOS desktop login + updater) or orcad (headless SSH, no GUI login)
  --orca-bin <path>                 Path to Orca CLI binary for plist rendering
  --output <path>                   Destination plist path (required for `render`)
  --grant-desktop-control           Explicit opt-in to allow paired servers to drive macOS GUI (OFF by default)
  -h, --help                        Show this help message
EOF
}

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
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
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import ipaddress, json, plistlib' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  die "Python 3.11+ with stdlib ipaddress/json/plistlib required"
}

if [ $# -gt 0 ]; then
  case "$1" in
    plan|render|install|status)
      ACTION="$1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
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
      [ $# -ge 2 ] || die "--mode requires native-service|plist"
      MODE="$2"
      shift 2
      ;;
    --host-name)
      [ $# -ge 2 ] || die "--host-name requires a value"
      HOST_NAME="$2"
      shift 2
      ;;
    --port)
      [ $# -ge 2 ] || die "--port requires a port number"
      ORCA_PORT="$2"
      shift 2
      ;;
    --bind)
      [ $# -ge 2 ] || die "--bind requires a Tailscale or loopback IP"
      BIND_IP="$2"
      shift 2
      ;;
    --pairing-address)
      [ $# -ge 2 ] || die "--pairing-address requires a tailnet hostname or IP"
      PAIRING_HOST="$2"
      shift 2
      ;;
    --runtime)
      [ $# -ge 2 ] || die "--runtime requires electron|orcad"
      RUNTIME_MODE="$2"
      shift 2
      ;;
    --orca-bin)
      [ $# -ge 2 ] || die "--orca-bin requires a path"
      ORCA_BIN="$2"
      shift 2
      ;;
    --output)
      [ $# -ge 2 ] || die "--output requires a file path"
      OUTPUT_PATH="$2"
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
      die "unknown option: $1"
      ;;
  esac
done

PYTHON_BIN="$(resolve_python)"

validate_inputs() {
  local allow_placeholder="0"
  if [ "${DRY_RUN}" = "true" ] || [ "${ACTION}" = "plan" ] || [ "${ACTION}" = "render" ]; then
    allow_placeholder="1"
  fi
  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${allow_placeholder}" <<'PY'
import ipaddress
import re
import sys

mode, host_name, port_s, bind_ip, pairing_host, runtime_mode, allow_ph = sys.argv[1:8]

forbidden_ports = {
    4001, 4002, 7496, 7497, 8796, 8798, 9223,
    5000, 7000,
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
}

def fail_closed(msg: str) -> None:
    print(f"FAIL-CLOSED: {msg}", file=sys.stderr)
    sys.exit(78)

if mode not in ("native-service", "plist"):
    fail_closed(f"unsupported --mode {mode!r} (expected native-service or plist)")

if runtime_mode not in ("electron", "orcad"):
    fail_closed(f"unsupported --runtime {runtime_mode!r} (expected electron or orcad)")

if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,62}", host_name):
    fail_closed(f"invalid --host-name {host_name!r}")

if host_name.lower() == "noesis":
    fail_closed("--host-name 'Noesis' collides with Noesis WSL hosts; use a distinct name such as 'Mac-SOTA'")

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
        f"--bind {bind_ip!r} refused; only 127.0.0.1 or Tailscale CGNAT 100.64.0.0/10 allowed (never 0.0.0.0 or public IPs)"
    )

norm_pair = pairing_host.strip().lower()
if not norm_pair or any(ch.isspace() or ch in ":/@?#" for ch in norm_pair):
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
        if is_placeholder and allow_ph != "1":
            fail_closed(
                f"placeholder --pairing-address {pairing_host!r} refused for live install; set MAC_TAILSCALE_HOST=<mac>.<tailnet>.ts.net"
            )
        pair_ok = True

if not pair_ok:
    fail_closed(
        f"--pairing-address {pairing_host!r} refused; must be a *.ts.net MagicDNS hostname, Tailscale 100.64.0.0/10 IP, or 127.0.0.1"
    )
PY
}

render_plist_file() {
  local dest="$1"
  [ -f "${PLIST_TEMPLATE}" ] || die "plist template missing: ${PLIST_TEMPLATE}"
  mkdir -p "$(dirname "${dest}")"
  "${PYTHON_BIN}" - \
    "${PLIST_TEMPLATE}" "${dest}" "${HOME}" "${ORCA_BIN}" "${ORCA_PORT}" \
    "${BIND_IP}" "${PAIRING_HOST}" "${RUNTIME_MODE}" "${GRANT_DESKTOP_CONTROL}" <<'PY'
import plistlib
import sys
from pathlib import Path

tpl_path, dest_path, home_dir, orca_bin, port, bind_ip, pair_host, runtime_mode, grant_dc = sys.argv[1:10]
raw = Path(tpl_path).read_text(encoding="utf-8")
doc = plistlib.loads(raw.encode("utf-8"))

def subst(val: str) -> str:
    return (
        val.replace("__HOME__", home_dir)
        .replace("__ORCA_BIN__", orca_bin)
        .replace("__ORCA_PORT__", port)
        .replace("__MAC_TAILSCALE_IP__", bind_ip)
        .replace("__MAC_TAILSCALE_HOST__", pair_host)
        .replace("__ORCA_SERVE_RUNTIME__", runtime_mode)
    )

prog_args = [subst(str(a)) for a in doc["ProgramArguments"]]
if grant_dc == "true" and "--grant-desktop-control" not in prog_args:
    prog_args.append("--grant-desktop-control")
doc["ProgramArguments"] = prog_args

env_vars = {str(k): subst(str(v)) for k, v in doc.get("EnvironmentVariables", {}).items()}
if runtime_mode == "electron":
    env_vars.pop("ORCA_SERVE_RUNTIME", None)
else:
    env_vars["ORCA_SERVE_RUNTIME"] = "orcad"
doc["EnvironmentVariables"] = env_vars
doc["StandardOutPath"] = subst(str(doc["StandardOutPath"]))
doc["StandardErrorPath"] = subst(str(doc["StandardErrorPath"]))

encoded = plistlib.dumps(doc, fmt=plistlib.FMT_XML, sort_keys=False)
# Re-parse round-trip verification before writing
parsed = plistlib.loads(encoded)
assert parsed["Label"] == "org.orca.serve.mac"
assert "--refuse-public" in parsed["ProgramArguments"]
assert "--supervise" in parsed["ProgramArguments"]
assert "--no-pairing" in parsed["ProgramArguments"]
Path(dest_path).write_bytes(encoded)
PY
  if command -v plutil >/dev/null 2>&1; then
    plutil -lint "${dest}" >/dev/null
  fi
}

cmd_plan() {
  validate_inputs
  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${GRANT_DESKTOP_CONTROL}" "${DRY_RUN}" <<'PY'
import json
import sys

mode, host_name, port, bind_ip, pair_host, runtime_mode, grant_dc, dry_run = sys.argv[1:9]
install_cmd = [
    "orca", "serve", "service", "install",
    "--port", port,
    "--bind", bind_ip,
    "--pairing-address", f"{pair_host}:{port}",
    "--refuse-public",
]
if runtime_mode == "orcad":
    install_cmd = ["env", "ORCA_SERVE_RUNTIME=orcad", *install_cmd]

doc = {
    "schema_version": "mac.orca-remote-serve-plan.v1",
    "mode": mode,
    "dry_run": dry_run == "true",
    "host_name": host_name,
    "bind": bind_ip,
    "port": int(port),
    "pairing_address": f"{pair_host}:{port}",
    "runtime_mode": runtime_mode,
    "refuse_public": True,
    "supervise": True,
    "no_pairing_in_logs": True,
    "grant_desktop_control": grant_dc == "true",
    "commands": {
        "set_distinct_host_name": f"orca host name {host_name}",
        "install_native_launchagent": " ".join(install_cmd),
        "manual_pair_for_noesis": f"orca pair --address {pair_host}:{port}",
        "register_on_noesis_wsl": f"orca environment add --name {host_name} --pairing-code '<PASTE_ORCA_PAIR_CODE>'",
        "dispatch_from_noesis": f"orca orchestration worker-start --on {host_name} --worktree new-top-level --repo id:<macRepoId> --agent claude --spec-file /tmp/task.md --json",
    },
    "notes": {
        "electron_vs_orcad": (
            "Use electron (default) when logged into macOS desktop for in-app updates; "
            "set ORCA_SERVE_RUNTIME=orcad when running over headless SSH with no desktop login."
        ),
        "secret_hygiene": "Never run `orca pair` in CI or commit pairing URLs; pair interactively at cutover.",
    },
}
print(json.dumps(doc, indent=2))
PY
}

cmd_render() {
  [ -n "${OUTPUT_PATH}" ] || die "render requires --output <path>"
  validate_inputs
  render_plist_file "${OUTPUT_PATH}"
  printf 'RENDERED_ORCA_PLIST_OK=%s\n' "${OUTPUT_PATH}"
}

cmd_install() {
  validate_inputs
  if [ "${DRY_RUN}" = "true" ]; then
    cmd_plan
    return 0
  fi
  [ "$(uname -s)" = "Darwin" ] || die "install is macOS-only (use --dry-run or render on non-Darwin hosts)"
  command -v orca >/dev/null 2>&1 || die "orca CLI not found on PATH; install Orca v1.4.281 Desktop first"

  orca host name "${HOST_NAME}"

  if [ "${MODE}" = "native-service" ]; then
    if [ "${RUNTIME_MODE}" = "orcad" ]; then
      ORCA_SERVE_RUNTIME=orcad orca serve service install \
        --port "${ORCA_PORT}" \
        --bind "${BIND_IP}" \
        --pairing-address "${PAIRING_HOST}:${ORCA_PORT}" \
        --refuse-public
    else
      orca serve service install \
        --port "${ORCA_PORT}" \
        --bind "${BIND_IP}" \
        --pairing-address "${PAIRING_HOST}:${ORCA_PORT}" \
        --refuse-public
    fi
  else
    local dest="${HOME}/Library/LaunchAgents/org.orca.serve.mac.plist"
    render_plist_file "${dest}"
    launchctl bootout "gui/$(id -u)/org.orca.serve.mac" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$(id -u)" "${dest}"
  fi

  printf 'Installed hardened Mac Orca serve (%s, host=%s, bind=%s:%s, --refuse-public).\n' \
    "${MODE}" "${HOST_NAME}" "${BIND_IP}" "${ORCA_PORT}"
  printf 'Next (interactive, never log token): orca pair --address %s:%s\n' "${PAIRING_HOST}" "${ORCA_PORT}"
}

cmd_status() {
  if ! command -v orca >/dev/null 2>&1; then
    printf '{"orca_cli_present":false}\n'
    return 1
  fi
  local host_out auth_state storage_kind svc_out
  host_out="$(orca host name 2>/dev/null || printf 'unknown')"
  auth_state="$(orca auth status --json 2>/dev/null | "${PYTHON_BIN}" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("result",{}).get("state","unknown"))' 2>/dev/null || printf 'unknown')"
  storage_kind="$(orca auth status --json 2>/dev/null | "${PYTHON_BIN}" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("result",{}).get("storage",{}).get("kind","unknown"))' 2>/dev/null || printf 'unknown')"
  svc_out="$(orca serve service status 2>/dev/null || printf 'unavailable')"
  "${PYTHON_BIN}" - "${host_out}" "${auth_state}" "${storage_kind}" "${svc_out}" <<'PY'
import json
import sys
host_out, auth_state, storage_kind, svc_out = sys.argv[1:5]
print(json.dumps({
    "orca_cli_present": True,
    "host_name": host_out.strip(),
    "auth_state": auth_state.strip(),
    "auth_storage_kind": storage_kind.strip(),
    "serve_service_status": svc_out.strip(),
}, indent=2))
PY
}

case "${ACTION}" in
  plan) cmd_plan ;;
  render) cmd_render ;;
  install) cmd_install ;;
  status) cmd_status ;;
  *) die "unknown action: ${ACTION}" ;;
esac
