#!/usr/bin/env bash
# Hardened native macOS Orca v1.4.288 remote server helper (Direction 2: Noesis/MASTER -> Mac).
# 100% upstream Orca primitives — zero custom plist templates or wrappers:
#   - Persistent desktop-login service: native `orca serve service install` (writes profile LaunchAgent
#     with internal `--supervise --no-pairing` and upstream SuccessfulExit=false crash-brake),
#     followed by `orca host name --environment local --name "<NAME>"` (cold-start safe).
#   - Headless SSH (no macOS GUI login): native foreground `env ORCA_SERVE_RUNTIME=orcad orca serve ...`.
# Least-privilege (`--grant-desktop-control` refused in all helper modes; grant only via `orca pair`),
# Bash 3.2+ and Linux portable, fail-closed (exit 78) on invalid/unsafe/ambiguous inputs.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ACTION="plan"
MODE=""
MODE_EXPLICIT="false"
HOST_NAME="${MAC_ORCA_HOST_NAME:-Mac-SOTA}"
ORCA_PORT="${MAC_ORCA_PORT:-6768}"
BIND_IP="${MAC_TAILSCALE_IP:-}"
PAIRING_HOST="${MAC_TAILSCALE_HOST:-}"
RUNTIME_MODE="${MAC_ORCA_SERVE_RUNTIME:-}"
RUNTIME_EXPLICIT="false"
if [ -n "${RUNTIME_MODE}" ]; then
  RUNTIME_EXPLICIT="true"
fi
GRANT_DESKTOP_CONTROL="false"
DRY_RUN="false"
HOST_NAME_RETRIES="${ORCA_HOST_NAME_RETRIES:-${MAC_ORCA_HOST_NAME_RETRIES:-5}}"
HOST_NAME_RETRY_DELAY="${ORCA_HOST_NAME_RETRY_DELAY:-${MAC_ORCA_HOST_NAME_RETRY_SECS:-1}}"

usage() {
  cat <<'EOF'
Usage: scripts/orca_mac_remote_serve.sh [plan|headless-cmd|install|status] [options]

Configure or inspect the hardened native macOS Orca v1.4.288 remote server so stationary
Noesis-WSL-SOTA / MASTER can dispatch supervised tasks to Mac (`--on Mac-SOTA`) strictly
over private Tailscale WireGuard (`--refuse-public`, zero custom LaunchAgent plists).

Actions:
  plan          Print illustrative validated native `orca serve service install` + `orca host name --environment local --name` plan (default)
  headless-cmd  Print copyable foreground `env ORCA_SERVE_RUNTIME=orcad orca serve ...` command for headless SSH (supports offline generation with explicit `--bind`, or auto-discovers via `tailscale ip -4` / `/Applications/Tailscale.app/Contents/MacOS/Tailscale ip -4` when `--bind` is omitted)
  install       Install native LaunchAgent first (`orca serve service install`), then set `orca host name --environment local --name` (macOS GUI login required)
  status        Read-only non-secret JSON status of local host name, auth state, and live serve service (fail-closed exit 1)

Options:
  --dry-run                         Side-effect-free preview (for `install`, verifies live read-only `tailscale ip -4` + real `--pairing-address`, never mutates disk)
  --mode native-service|headless-ssh
                                    native-service (default for plan/install; macOS GUI LaunchAgent)
                                    or headless-ssh (foreground `ORCA_SERVE_RUNTIME=orcad orca serve`)
  --host-name <name>                Distinct Orca host name (default: Mac-SOTA; reserves Noesis/Noesis-WSL-*)
  --port <port>                     Orca server TCP port (default: 6768)
  --bind <ip>                       Tailscale IPv4 (100.64.0.0/10) or 127.0.0.1 (`install` [live & --dry-run] verifies ownership via local `tailscale ip -4` or `/Applications/Tailscale.app/Contents/MacOS/Tailscale ip -4`; `headless-cmd` auto-discovers when omitted and supports offline generation when an explicit valid `--bind` is passed)
  --pairing-address <host>          Tailscale MagicDNS host (*.ts.net) or Tailscale IP (no port/scheme/whitespace)
  --runtime electron|orcad          electron (default for native-service) or orcad (headless-ssh only)
  --grant-desktop-control           Always refused (exit 78); grant desktop control only interactively via `orca pair --address "<HOST>:<PORT>" --grant-desktop-control`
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
    if [ -n "${cand}" ] && [ -x "${cand}" ] && "${cand}" -c 'import ipaddress, json, subprocess' >/dev/null 2>&1 </dev/null; then
      printf '%s' "${cand}"
      return 0
    fi
  done
  die "Python 3.11+ with stdlib ipaddress/json/subprocess required"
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
      MODE_EXPLICIT="true"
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
      RUNTIME_EXPLICIT="true"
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
      fail_closed "unsupported option '$1' (run with --help for native Orca v1.4.288 options)"
      ;;
  esac
done

PYTHON_BIN="$(resolve_python)"

if [ "${GRANT_DESKTOP_CONTROL}" = "true" ]; then
  fail_closed "--grant-desktop-control is rejected in all helper modes (unsupported by 'orca serve service install' and incompatible with 'orca serve --no-pairing'); grant desktop control only interactively per paired client via 'orca pair --address \"<HOST>:<PORT>\" --grant-desktop-control'"
fi

# Validate explicit --mode and --runtime BEFORE applying action defaults.
if [ "${MODE_EXPLICIT}" = "true" ]; then
  case "${MODE}" in
    native-service|headless-ssh) ;;
    *) fail_closed "unsupported --mode '${MODE}' (expected native-service or headless-ssh)" ;;
  esac
fi
if [ "${RUNTIME_EXPLICIT}" = "true" ]; then
  case "${RUNTIME_MODE}" in
    electron|orcad) ;;
    *) fail_closed "unsupported --runtime '${RUNTIME_MODE}' (expected electron or orcad)" ;;
  esac
fi

# Resolve consistent action/mode/runtime defaults and reject contradictions.
if [ "${ACTION}" = "headless-cmd" ]; then
  if [ "${MODE_EXPLICIT}" = "true" ] && [ "${MODE}" != "headless-ssh" ]; then
    fail_closed "'headless-cmd' requires --mode headless-ssh (got --mode '${MODE}')"
  fi
  if [ "${RUNTIME_EXPLICIT}" = "true" ] && [ "${RUNTIME_MODE}" != "orcad" ]; then
    fail_closed "'headless-cmd' requires --runtime orcad (got --runtime '${RUNTIME_MODE}')"
  fi
  MODE="headless-ssh"
  RUNTIME_MODE="orcad"
else
  if [ -z "${MODE}" ]; then
    MODE="native-service"
  fi
  if [ "${MODE}" = "headless-ssh" ]; then
    if [ "${RUNTIME_EXPLICIT}" = "true" ] && [ "${RUNTIME_MODE}" != "orcad" ]; then
      fail_closed "--mode headless-ssh requires --runtime orcad (got --runtime '${RUNTIME_MODE}')"
    fi
    RUNTIME_MODE="orcad"
  else
    if [ -z "${RUNTIME_MODE}" ]; then
      RUNTIME_MODE="electron"
    fi
  fi
fi

# Single-call Tailscale IPv4 discovery populated directly in caller scope (NEVER inside $(...)).
# Falls back to invoking the macOS .app bundle binary directly when `tailscale` is not on PATH
# (symlinking the .app binary into ~/.local/bin/tailscale crashes Swift BundleIdentifiers.swift:49).
DISCOVERED_TAILSCALE_IPV4=""
TAILSCALE_IPV4_DISCOVERED="false"
discover_tailscale_ipv4() {
  if [ "${TAILSCALE_IPV4_DISCOVERED}" = "true" ]; then
    return 0
  fi
  local ts_bin ts_app_bin validated=""
  ts_app_bin="${MAC_TAILSCALE_APP_BIN-/Applications/Tailscale.app/Contents/MacOS/Tailscale}"
  ts_bin="$(command -v tailscale 2>/dev/null || true)"
  if [ -z "${ts_bin}" ] && [ -n "${ts_app_bin}" ] && [ -f "${ts_app_bin}" ] && [ -x "${ts_app_bin}" ]; then
    ts_bin="${ts_app_bin}"
  fi
  if [ -z "${ts_bin}" ]; then
    fail_closed "tailscale CLI not found on PATH or at ${ts_app_bin:-/Applications/Tailscale.app/Contents/MacOS/Tailscale}; live discovery requires 'tailscale ip -4' (or pass --bind 127.0.0.1)"
  fi
  validated="$("${PYTHON_BIN}" - "${ts_bin}" <<'PY'
import ipaddress
import subprocess
import sys

proc = subprocess.run([sys.argv[1], "ip", "-4"], capture_output=True, text=True, check=False)
if proc.returncode != 0:
    print(
        f"FAIL-CLOSED: 'tailscale ip -4' failed with exit {proc.returncode}; bring Tailscale up before proceeding",
        file=sys.stderr,
    )
    sys.exit(78)

raw = proc.stdout
if not raw:
    print("FAIL-CLOSED: 'tailscale ip -4' emitted empty output", file=sys.stderr)
    sys.exit(78)

# Strip at most one standard trailing newline; preserve leading/trailing blank lines to reject them.
if raw.endswith("\r\n"):
    body = raw[:-2]
elif raw.endswith("\n"):
    body = raw[:-1]
else:
    body = raw

lines = body.split("\n")
if len(lines) != 1:
    print(
        f"FAIL-CLOSED: 'tailscale ip -4' must emit exactly 1 raw IPv4 line with zero blank lines (got {len(lines)} lines)",
        file=sys.stderr,
    )
    sys.exit(78)

cand = lines[0]
if cand.endswith("\r"):
    cand = cand[:-1]

if not cand or cand != cand.strip() or any(ch.isspace() or ord(ch) < 32 for ch in cand):
    print(
        f"FAIL-CLOSED: 'tailscale ip -4' emitted blank or whitespace-padded output: {raw!r}",
        file=sys.stderr,
    )
    sys.exit(78)

try:
    ip_obj = ipaddress.ip_address(cand)
except ValueError:
    print(f"FAIL-CLOSED: 'tailscale ip -4' emitted non-IP output: {cand!r}", file=sys.stderr)
    sys.exit(78)

if not isinstance(ip_obj, ipaddress.IPv4Address) or ip_obj not in ipaddress.IPv4Network("100.64.0.0/10"):
    print(
        f"FAIL-CLOSED: 'tailscale ip -4' emitted non-Tailscale CGNAT IPv4: {cand!r}",
        file=sys.stderr,
    )
    sys.exit(78)

print(cand)
PY
)"
  DISCOVERED_TAILSCALE_IPV4="${validated}"
  TAILSCALE_IPV4_DISCOVERED="true"
}

BIND_IS_SAMPLE="false"
PAIRING_IS_SAMPLE="false"
INPUTS_PREPARED="false"

# Shared single-source-of-truth command arrays populated by prepare_and_validate_inputs.
SERVICE_INSTALL_ARGV=()
SERVICE_PREVIEW_ARGV=()
HOST_NAME_ARGV=()
HEADLESS_SERVE_ARGV=()

validate_retry_config() {
  "${PYTHON_BIN}" - "${HOST_NAME_RETRIES}" "${HOST_NAME_RETRY_DELAY}" <<'PY'
import re
import sys

retries_s, delay_s = sys.argv[1:3]

def fail_closed(msg: str) -> None:
    print(f"FAIL-CLOSED: {msg}", file=sys.stderr)
    sys.exit(78)

for label, raw in (
    ("ORCA_HOST_NAME_RETRIES", retries_s),
    ("ORCA_HOST_NAME_RETRY_DELAY", delay_s),
):
    if raw != raw.strip() or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        fail_closed(f"{label} must not contain whitespace: {raw!r}")

if not re.fullmatch(r"[1-9][0-9]*", retries_s):
    fail_closed(
        f"ORCA_HOST_NAME_RETRIES must be a positive integer >= 1 (got {retries_s!r})"
    )

if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", delay_s):
    fail_closed(
        f"ORCA_HOST_NAME_RETRY_DELAY must be a non-negative integer or decimal seconds (got {delay_s!r})"
    )
PY
}

prepare_and_validate_inputs() {
  if [ "${INPUTS_PREPARED}" = "true" ]; then
    return 0
  fi

  # Validate retry configuration BEFORE any Tailscale or Orca invocation.
  validate_retry_config

  local allow_sample="0"
  if [ "${ACTION}" = "plan" ]; then
    allow_sample="1"
  fi

  if [ "${MODE}" = "native-service" ] && [ "${RUNTIME_MODE}" = "orcad" ]; then
    fail_closed "native 'orca serve service install' persists only PATH and ORCA_USER_DATA_PATH and bootstraps macOS gui/<uid> (so --runtime orcad cannot persist into LaunchAgent); for headless SSH with no desktop login, run 'scripts/orca_mac_remote_serve.sh headless-cmd --bind \"<TAILSCALE_IP>\" --pairing-address \"<MAC_MAGICDNS>\"'"
  fi

  if [ "${MODE}" = "headless-ssh" ] && [ "${ACTION}" = "install" ]; then
    fail_closed "'install' provisions a native macOS GUI LaunchAgent and does not support --mode headless-ssh; use 'headless-cmd' to launch foreground 'env ORCA_SERVE_RUNTIME=orcad orca serve ...' over SSH"
  fi

  if [ -z "${BIND_IP}" ]; then
    if [ "${allow_sample}" = "1" ]; then
      BIND_IP="100.64.0.10"
      BIND_IS_SAMPLE="true"
    else
      discover_tailscale_ipv4
      BIND_IP="${DISCOVERED_TAILSCALE_IPV4}"
    fi
  fi

  if [ -z "${PAIRING_HOST}" ]; then
    if [ "${allow_sample}" = "1" ]; then
      PAIRING_HOST="mac-sota.example.ts.net"
      PAIRING_IS_SAMPLE="true"
    else
      fail_closed "${ACTION} requires real --pairing-address \"<mac>.<tailnet>.ts.net\" (or MAC_TAILSCALE_HOST); illustrative placeholders are allowed only in 'plan'"
    fi
  fi

  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${allow_sample}" "${ACTION}" <<'PY'
import ipaddress
import re
import sys

mode, host_name, port_s, bind_ip, pairing_host, runtime_mode, allow_sample, action = sys.argv[1:9]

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
        if is_placeholder and allow_sample != "1":
            fail_closed(
                f"placeholder --pairing-address {pairing_host!r} refused for '{action}'; pass real --pairing-address \"<mac>.<tailnet>.ts.net\""
            )
        pair_ok = True

if not pair_ok:
    fail_closed(
        f"--pairing-address {pairing_host!r} refused; must be a *.ts.net MagicDNS hostname, Tailscale 100.64.0.0/10 IP, or 127.0.0.1"
    )
PY

  # For `install` (live AND --dry-run) with a Tailscale IP, verify ownership against host `tailscale ip -4`
  # reusing the single cached discovery result from caller scope (zero duplicate `tailscale` calls).
  if [ "${ACTION}" = "install" ] && [ "${BIND_IP}" != "127.0.0.1" ]; then
    discover_tailscale_ipv4
    if [ "${BIND_IP}" != "${DISCOVERED_TAILSCALE_IPV4}" ]; then
      fail_closed "--bind ${BIND_IP} does not match this host's live 'tailscale ip -4' (${DISCOVERED_TAILSCALE_IPV4})"
    fi
  fi

  local pair_endpoint="${PAIRING_HOST}:${ORCA_PORT}"
  SERVICE_INSTALL_ARGV=(
    orca serve service install
    --port "${ORCA_PORT}"
    --bind "${BIND_IP}"
    --pairing-address "${pair_endpoint}"
    --refuse-public
  )
  SERVICE_PREVIEW_ARGV=(
    "${SERVICE_INSTALL_ARGV[@]}"
    --dry-run
  )
  HOST_NAME_ARGV=(
    orca host name
    --environment local
    --name "${HOST_NAME}"
  )
  HEADLESS_SERVE_ARGV=(
    env ORCA_SERVE_RUNTIME=orcad
    orca serve
    --supervise
    --no-pairing
    --port "${ORCA_PORT}"
    --bind "${BIND_IP}"
    --pairing-address "${pair_endpoint}"
    --refuse-public
  )
  INPUTS_PREPARED="true"
}

emit_plan_json() {
  prepare_and_validate_inputs
  "${PYTHON_BIN}" - \
    "${MODE}" "${HOST_NAME}" "${ORCA_PORT}" "${BIND_IP}" "${PAIRING_HOST}" \
    "${RUNTIME_MODE}" "${DRY_RUN}" "${BIND_IS_SAMPLE}" "${PAIRING_IS_SAMPLE}" \
    --install-argv "${SERVICE_INSTALL_ARGV[@]}" \
    --preview-argv "${SERVICE_PREVIEW_ARGV[@]}" \
    --host-argv "${HOST_NAME_ARGV[@]}" \
    --headless-argv "${HEADLESS_SERVE_ARGV[@]}" <<'PY'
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
    dry_run,
    bind_is_sample,
    pair_is_sample,
) = sys.argv[1:10]

rest = sys.argv[10:]
buckets = {
    "--install-argv": [],
    "--preview-argv": [],
    "--host-argv": [],
    "--headless-argv": [],
}
cur = None
for tok in rest:
    if tok in buckets:
        cur = tok
    elif cur is not None:
        buckets[cur].append(tok)

install_argv = buckets["--install-argv"]
preview_argv = buckets["--preview-argv"]
host_argv = buckets["--host-argv"]
headless_argv = buckets["--headless-argv"]
pair_endpoint = f"{pair_host}:{port}"

execution_order = (
    ["headless_ssh_serve"]
    if mode == "headless-ssh"
    else ["install_native_launchagent", "set_distinct_host_name"]
)

doc = {
    "schema_version": "mac.orca-remote-serve-plan.v3",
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
    "grant_desktop_control": False,
    "execution_order": execution_order,
    "argv": {
        "install_native_launchagent": install_argv,
        "preview_native_launchagent": preview_argv,
        "set_distinct_host_name": host_argv,
        "headless_ssh_serve": headless_argv,
    },
    "commands": {
        "install_native_launchagent": shlex.join(install_argv),
        "preview_native_launchagent": shlex.join(preview_argv),
        "set_distinct_host_name": shlex.join(host_argv),
        "headless_ssh_serve": shlex.join(headless_argv),
        "manual_pair_for_noesis": f"orca pair --address {shlex.quote(pair_endpoint)}",
        "register_on_noesis_wsl": f"orca environment add --name {shlex.quote(host_name)} --pairing-code '<PASTE_ORCA_PAIR_CODE>'",
        "dispatch_from_noesis": f"orca orchestration worker-start --on {shlex.quote(host_name)} --worktree new-top-level --repo 'id:<macRepoId>' --agent antigravity --model gemini-4-neon-xhigh --spec-file /tmp/task.md --json",
    },
    "notes": {
        "cold_start_order": (
            "Install and start the native LaunchAgent FIRST (`orca serve service install`), then apply "
            "`orca host name --environment local --name \"<NAME>\"` so cold profiles do not fail with runtime_unavailable."
        ),
        "native_launchagent": (
            "Pure upstream `orca serve service install` writes the profile-scoped LaunchAgent with internal "
            "`--supervise --no-pairing` and SuccessfulExit=false crash-brake (requires macOS GUI login domain gui/<uid>)."
        ),
        "headless_ssh_orcad": (
            "Over headless SSH with no desktop login, run the foreground `env ORCA_SERVE_RUNTIME=orcad orca serve ...` command "
            "(Node runtime without in-app updater)."
        ),
        "desktop_control_least_privilege": (
            "Desktop control is OFF by default and rejected in all helper modes; grant only interactively per paired client "
            "via `orca pair --address \"<HOST>:<PORT>\" --grant-desktop-control`."
        ),
        "secret_hygiene": "Never run `orca pair` in CI or commit pairing URLs; pair interactively at cutover.",
    },
}
print(json.dumps(doc, indent=2))
PY
}

cmd_plan() {
  emit_plan_json
}

cmd_headless_cmd() {
  prepare_and_validate_inputs
  "${PYTHON_BIN}" - "${HEADLESS_SERVE_ARGV[@]}" <<'PY'
import shlex
import sys

print(shlex.join(sys.argv[1:]))
PY
}

cmd_install() {
  prepare_and_validate_inputs
  if [ "${DRY_RUN}" = "true" ]; then
    emit_plan_json
    return 0
  fi
  if [ "${MAC_ORCA_ALLOW_NON_DARWIN_TEST:-0}" != "1" ] && [ "$(uname -s)" != "Darwin" ]; then
    fail_closed "live install is macOS-only (requires macOS GUI LaunchAgent domain gui/<uid>; use --dry-run or headless-cmd on non-Darwin hosts)"
  fi
  command -v orca >/dev/null 2>&1 || fail_closed "orca CLI not found on PATH; install Orca v1.4.288 Desktop first"

  # 1. Cold-start safe: install/start native LaunchAgent FIRST so local runtime answers.
  "${SERVICE_INSTALL_ARGV[@]}"

  # 2. Apply distinct local host name explicitly pinned to `--environment local` (never ambient ORCA_ENVIRONMENT).
  local attempt=1 renamed="false"
  while [ "${attempt}" -le "${HOST_NAME_RETRIES}" ]; do
    if "${HOST_NAME_ARGV[@]}"; then
      renamed="true"
      break
    fi
    if [ "${attempt}" -lt "${HOST_NAME_RETRIES}" ] && [ "${HOST_NAME_RETRY_DELAY}" != "0" ] && [ "${HOST_NAME_RETRY_DELAY}" != "0.0" ]; then
      sleep "${HOST_NAME_RETRY_DELAY}"
    fi
    attempt=$((attempt + 1))
  done

  if [ "${renamed}" != "true" ]; then
    printf 'WARN: native LaunchAgent installed, but local runtime did not yet answer host rename after %s attempt(s).\n' "${HOST_NAME_RETRIES}" >&2
    printf 'Run once Orca finishes starting: orca host name --environment local --name %s\n' "${HOST_NAME}" >&2
    return 1
  fi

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
  host_raw="$(orca host name --environment local --json 2>/dev/null)"
  host_rc=$?
  # Orca v1.4.288 rejects `--environment` on `orca auth status` (strictly local host);
  # clear ambient ORCA_ENVIRONMENT / ORCA_PAIRING_CODE inside the subshell instead.
  auth_raw="$(unset ORCA_ENVIRONMENT ORCA_PAIRING_CODE; orca auth status --json 2>/dev/null)"
  auth_rc=$?
  svc_raw="$(orca serve service status --json 2>/dev/null)"
  svc_rc=$?
  set -e

  "${PYTHON_BIN}" - \
    "${host_rc}" "${host_raw}" "${auth_rc}" "${auth_raw}" "${svc_rc}" "${svc_raw}" <<'PY'
import json
import sys

host_rc_s, host_raw, auth_rc_s, auth_raw, svc_rc_s, svc_raw = sys.argv[1:7]

# Recognized non-signed-in states in pinned Orca v1.4.288 (`orcaAccount.status` / `auth status`).
KNOWN_NON_SIGNED_IN_STATES = {"signed-out", "reconnect-required", "unconfigured"}

def parse_json_envelope(raw: str):
    if not raw.strip():
        return None
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(doc, dict):
        return None
    return doc

def parse_strict_probe(rc_s: str, raw: str):
    rc = int(rc_s)
    doc = parse_json_envelope(raw)
    if rc != 0 or doc is None or doc.get("ok") is not True:
        return False, doc
    return True, doc

def parse_auth_probe(rc_s: str, raw: str):
    # Native Orca v1.4.288 contract:
    #   - exit 0 ONLY when result.state == "signed-in"
    #   - exit 1 ONLY for recognized non-signed-in states (signed-out, reconnect-required, unconfigured)
    rc = int(rc_s)
    doc = parse_json_envelope(raw)
    if doc is None or doc.get("ok") is not True:
        return False, "auth_status_probe_failed", doc
    res = doc.get("result")
    state = res.get("state") if isinstance(res, dict) else None
    if not isinstance(state, str) or not state:
        return False, "auth_status_probe_failed", doc
    if rc == 0:
        if state == "signed-in":
            return True, None, doc
        return False, "auth_status_contract_mismatch", doc
    if rc == 1:
        if state in KNOWN_NON_SIGNED_IN_STATES:
            return True, None, doc
        return False, "auth_status_contract_mismatch", doc
    return False, "auth_status_probe_failed", doc

host_ok, host_doc = parse_strict_probe(host_rc_s, host_raw)
auth_ok, auth_err, auth_doc = parse_auth_probe(auth_rc_s, auth_raw)
svc_ok, svc_doc = parse_strict_probe(svc_rc_s, svc_raw)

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
svc_detail = svc_res.get("detail") if isinstance(svc_res, dict) else None

failures = []
if not host_ok or not isinstance(machine_name, str) or not machine_name:
    failures.append("host_name_probe_failed")
if not auth_ok:
    failures.append(auth_err or "auth_status_probe_failed")
if not svc_ok or not isinstance(svc_verdict, str) or not svc_verdict:
    failures.append("serve_service_status_probe_failed")
else:
    if svc_installed is not True:
        failures.append("serve_service_not_installed")
    if svc_verdict == "unverifiable":
        failures.append("serve_service_status_unverifiable")
    elif svc_verdict != "live":
        failures.append("serve_service_not_running")
    elif isinstance(svc_detail, str) and svc_detail.strip().lower() == "not loaded":
        failures.append("serve_service_not_loaded")

ok = len(failures) == 0
out = {
    "orca_cli_present": True,
    "ok": ok,
    "host_name": machine_name if host_ok else "unavailable",
    "platform": platform if host_ok else "unavailable",
    "signed_in": (auth_state == "signed-in") if auth_ok else None,
    "auth_state": auth_state if auth_ok else "unavailable",
    "auth_storage_kind": storage_kind if auth_ok else "unavailable",
    "serve_service": {
        "installed": svc_installed if svc_ok else None,
        "manager": svc_manager if svc_ok else None,
        "name": svc_name if svc_ok else None,
        "verdict": svc_verdict if svc_ok else "unavailable",
        "detail": svc_detail if svc_ok else "unavailable",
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
