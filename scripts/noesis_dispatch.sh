#!/usr/bin/env bash
# Dual-machine Mac -> Noesis remote dispatch, portal tunnel, offline mirror, and plugin installer CLI.
# Strictly zero hardcoded user home paths or private tailnet IDs; macOS Bash 3.2+ and Linux portable;
# fail-closed on broker ports (MAC_BROKER_PORTS=0) and isolates jobs in NOESIS_WORKSPACES_ROOT (<job-id>)
# without modifying tracked working files inside NOESIS_REPO_ROOT (~/noesis on the WSL account).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NOESIS_SSH_HOST="${NOESIS_SSH_HOST:-noesis}"
NOESIS_PORTAL_HOST="${NOESIS_PORTAL_HOST:-noesis-portals}"
NOESIS_TAILSCALE_HOST="${NOESIS_TAILSCALE_HOST:-noesis.example.ts.net}"
NOESIS_ALLOWED_TAILNET_SUFFIX="${NOESIS_ALLOWED_TAILNET_SUFFIX:-.ts.net}"
NOESIS_SSH_PORT="${NOESIS_SSH_PORT:-2222}"
NOESIS_ORCA_PORT="${NOESIS_ORCA_PORT:-6768}"
# Operational defaults live on the WSL account's native ext4 home. Disk-Z (/mnt/z) keeps only
# cold backups and dated observations; run-job and tmux-job refuse 9p/DrvFs paths.
NOESIS_REPO_ROOT="${NOESIS_REPO_ROOT:-~/noesis}"
NOESIS_WORKSPACES_ROOT="${NOESIS_WORKSPACES_ROOT:-}"
NOESIS_DATA_ROOT="${NOESIS_DATA_ROOT:-~/sota-data}"
NOESIS_MANIFESTS_ROOT="${NOESIS_MANIFESTS_ROOT:-~/sota-data/manifests}"
# Declared cold roots (colon-separated) hold backups only. No launch role may resolve into them,
# whatever filesystem backs them and whether or not they are mounted.
NOESIS_COLD_ROOTS="${NOESIS_COLD_ROOTS:-/mnt/z}"
# The producer attests each publication in mirror_publication.json (see the federation contract).
NOESIS_MIRROR_SOURCE_ID="${NOESIS_MIRROR_SOURCE_ID:-noesis-sota:sota-data/manifests}"
NOESIS_MIRROR_MAX_AGE_HOURS="${NOESIS_MIRROR_MAX_AGE_HOURS:-168}"
PROBE_TIMEOUT_SECS="${NOESIS_PROBE_TIMEOUT_SECS:-1.5}"

MIRROR_DIR="${NOESIS_OFFLINE_MIRROR_DIR:-${HOME}/.cache/noesis-offline-mirror}"
MIRROR_MAX_MANIFEST_SIZE="${NOESIS_MIRROR_MAX_MANIFEST_SIZE:-10m}"
MIRROR_MAX_TEARSHEET_SIZE="${NOESIS_MIRROR_MAX_TEARSHEET_SIZE:-25m}"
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
  NOESIS_REPO_ROOT        Selected remote primary (absolute path or ~/path, default ~/noesis)
  NOESIS_DATA_ROOT        Job TIER0_DATA_ROOT (absolute path or ~/path, default ~/sota-data)
  NOESIS_MANIFESTS_ROOT   Mirrored manifests and the jobs/ log parent (default ~/sota-data/manifests)
  NOESIS_COLD_ROOTS       Colon-separated cold backup roots refused in every launch role (default /mnt/z)
  NOESIS_MIRROR_SOURCE_ID Producer source ID required in mirror_publication.json
  NOESIS_ORCA_USER_DATA_PATH  Optional remote Orca profile directory (absolute path or ~/path)
  NOESIS_WORKSPACES_ROOT  Explicit final parent of the job worktree (absolute path or ~/path)

On 2026-12-03 headless noesis and mac-sota-ecosystem used /mnt/z/workspaces.
Their ext4 migration target was workspaces under the WSL user's home. Headless
AGY and recent GUI children used orca/workspaces under that user's home.
The December 4 owner check confirmed these bases and nesting on both profiles.
Resolve the executing profile and project before dispatch (see ADR-0007).
run-job and tmux-job resolve the primary, data root, jobs/ log directory and worktree
base on the WSL host and refuse any that is not native ext4 (9p/DrvFs refused, including
symlinks, bind mounts and overrides). Home-relative paths expand on the WSL account.

Commands:
  probe                                   Fast (<=1.5s) Tailscale TCP/HTTPS reachability probe (JSON)
  run-job --id <id> --cmd <shell-cmd>     Sleep-proof systemd-run --user job in an isolated remote project worktree
          [--base-ref origin/main] [--memory-high 16G] [--memory-max 24G] [--cpu-quota 800%] [--readonly]
  tmux-job --id <id> --cmd <shell-cmd>    Detached tmux job in an isolated remote project worktree
           [--base-ref origin/main] [--readonly]
  portal-tunnel start|stop|status         Manage SSH LocalForward tunnel (1420,8000,6900,4213,2718; zero broker ports)
  sync-mirror                             Bounded read-only mirror of NOESIS_MANIFESTS_ROOT (native_dashboard, H111..H113, persymbol_e2e) & tearsheets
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

validate_base_ref() {
  local ref="$1"
  case "${ref}" in
    ""|-*|.*|*..*|*[^a-zA-Z0-9._/@-]*)
      die "invalid --base-ref '${ref}' (must not start with '-' or '.', contain '..', or non-ref chars)"
      ;;
  esac
  if [ "${#ref}" -gt 128 ]; then
    die "invalid --base-ref '${ref}' (max length 128)"
  fi
}

validate_ssh_alias() {
  local alias="$1"
  local label="$2"
  case "${alias}" in
    ""|-*|.*|*[^a-zA-Z0-9._-]*)
      die "invalid ${label} '${alias}' (must start with alphanumeric and contain only [a-zA-Z0-9._-])"
      ;;
  esac
  if [ "${#alias}" -gt 128 ]; then
    die "invalid ${label} '${alias}' (max length 128)"
  fi
}

validate_size_spec() {
  local spec="$1"
  local label="$2"
  case "${spec}" in
    ""|-*|0|*[^0-9kKmMgGbB]*)
      die "invalid ${label} '${spec}' (expected positive size like 10m or 25m)"
      ;;
  esac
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

PYTHON_BIN="${PYTHON_BIN:-}"
ensure_python() {
  if [ -n "${PYTHON_BIN}" ] && [ -x "${PYTHON_BIN}" ]; then
    return 0
  fi
  PYTHON_BIN="$(resolve_python)"
}

assert_zero_mac_broker_ports() {
  if [ "$(uname -s)" != "Darwin" ] && [ -d "/mnt/z/noesis" ] && [ "${NOESIS_FORCE_BROKER_PORT_CHECK:-0}" != "1" ]; then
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
      die "MAC_BROKER_PORTS=0 probe failed (lsof exit=${probe_rc})"
    fi
  elif [ -n "${ss_bin}" ]; then
    set +e
    raw_out="$("${ss_bin}" -lntH 2>&1)"
    probe_rc=$?
    set -e
    if [ "${probe_rc}" -ne 0 ]; then
      die "MAC_BROKER_PORTS=0 probe failed (ss exit=${probe_rc})"
    fi
  else
    die "MAC_BROKER_PORTS=0 probe unavailable (neither lsof nor ss found)"
  fi

  local port
  for port in 4001 4002 7496 7497 8796 8798 9223; do
    if grep -Eq "[:.]${port}([[:space:]]|$)" <<< "${raw_out}"; then
      die "MAC_BROKER_PORTS=0 invariant violated: local TCP listener detected on forbidden broker/CDP port ${port}"
    fi
  done
}

assert_portal_tunnel_ssh_config_safe() {
  ensure_python
  validate_ssh_alias "${NOESIS_PORTAL_HOST}" "NOESIS_PORTAL_HOST"
  local ssh_cfg_out ssh_rc=0
  set +e
  if [ -n "${NOESIS_SSH_CONFIG_FILE:-}" ]; then
    ssh_cfg_out="$(ssh -F "${NOESIS_SSH_CONFIG_FILE}" -G -- "${NOESIS_PORTAL_HOST}" 2>&1)"
  else
    ssh_cfg_out="$(ssh -G -- "${NOESIS_PORTAL_HOST}" 2>&1)"
  fi
  ssh_rc=$?
  set -e
  if [ "${ssh_rc}" -ne 0 ] || [ -z "${ssh_cfg_out}" ]; then
    die "failed to inspect SSH config via 'ssh -G ${NOESIS_PORTAL_HOST}' (rc=${ssh_rc}); refusing fail-open tunnel start"
  fi
  "${PYTHON_BIN}" - "${ssh_cfg_out}" <<'PY' || die "SSH LocalForward policy violated for ${NOESIS_PORTAL_HOST}"
import sys

forbidden_ports = {"4001", "4002", "7496", "7497", "8796", "8798", "9223"}
forbidden_airplay_ports = {"5000", "7000"}
forbidden_studio_ports = {"9981", "9870", "9876", "13316", "9877", "57120", "57110"}
allowed_portal_ports = {"1420", "8000", "6900", "4213", "2718"}
loopback = {"127.0.0.1", "localhost", "::1"}

def is_forbidden_broker_host(host: str) -> bool:
    h = host.strip().lower().rstrip(".")
    if not h:
        return False
    if h in {"alpaca.markets", "interactivebrokers.com", "ibkr.com", "ibgateway"}:
        return True
    return h.endswith((".alpaca.markets", ".interactivebrokers.com", ".ibkr.com"))

gateway_ports = "no"
lines = [ln.strip() for ln in sys.argv[1].splitlines() if ln.strip()]
for ln in lines:
    parts = ln.split()
    if len(parts) >= 2 and parts[0].lower() == "gatewayports":
        gateway_ports = parts[1].lower()

def split_host_port(spec: str):
    spec = spec.strip()
    if ":" in spec:
        host, _, port = spec.rpartition(":")
        return host.strip("[]").lower(), port
    return "", spec

forwarded_ports = []
for ln in lines:
    parts = ln.split()
    if not parts:
        continue
    key = parts[0].lower()
    if key == "remoteforward":
        print(f"refused RemoteForward in portal tunnel config: {ln}", file=sys.stderr)
        sys.exit(1)
    if key == "dynamicforward" and len(parts) >= 2:
        bhost, bport = split_host_port(parts[1])
        if bhost:
            if bhost not in loopback:
                print(f"refused non-loopback DynamicForward bind: {parts[1]}", file=sys.stderr)
                sys.exit(1)
        elif gateway_ports != "no":
            print(f"refused wildcard DynamicForward with GatewayPorts={gateway_ports}: {parts[1]}", file=sys.stderr)
            sys.exit(1)
        if bport in forbidden_ports or bport in forbidden_airplay_ports or bport in forbidden_studio_ports:
            print(f"refused forbidden port in DynamicForward: {parts[1]}", file=sys.stderr)
            sys.exit(1)
    if key == "localforward" and len(parts) >= 3:
        bhost, bport = split_host_port(parts[1])
        thost, tport = split_host_port(parts[2])
        if bhost:
            if bhost not in loopback:
                print(f"refused non-loopback LocalForward bind: {parts[1]}", file=sys.stderr)
                sys.exit(1)
        elif gateway_ports != "no":
            print(f"refused wildcard LocalForward with GatewayPorts={gateway_ports}: {parts[1]}", file=sys.stderr)
            sys.exit(1)
        if is_forbidden_broker_host(thost):
            print(f"refused forbidden broker target host in LocalForward: {parts[2]}", file=sys.stderr)
            sys.exit(1)
        if bport in forbidden_ports or tport in forbidden_ports:
            print(f"refused forbidden broker/CDP port in LocalForward: {parts[1]} -> {parts[2]}", file=sys.stderr)
            sys.exit(1)
        if bport in forbidden_airplay_ports:
            print(f"refused macOS AirPlay bind port in LocalForward: {parts[1]}", file=sys.stderr)
            sys.exit(1)
        if bport in forbidden_studio_ports or tport in forbidden_studio_ports:
            print(f"refused creative studio port in LocalForward: {parts[1]} -> {parts[2]}", file=sys.stderr)
            sys.exit(1)
        if thost not in loopback:
            print(f"refused non-loopback target host in LocalForward: {parts[2]}", file=sys.stderr)
            sys.exit(1)
        if bport not in allowed_portal_ports or tport not in allowed_portal_ports:
            print(f"refused non-allowlisted portal port in LocalForward: {parts[1]} -> {parts[2]}", file=sys.stderr)
            sys.exit(1)
        if bport not in forwarded_ports:
            forwarded_ports.append(bport)
if not forwarded_ports:
    print("refused portal tunnel config with zero allowlisted LocalForward entries", file=sys.stderr)
    sys.exit(1)
print(",".join(forwarded_ports))
PY
}

cmd_probe() {
  ensure_python
  local probe_json="" probe_rc=0
  set +e
  probe_json="$("${PYTHON_BIN}" - \
    "${NOESIS_TAILSCALE_HOST}" "${NOESIS_ALLOWED_TAILNET_SUFFIX}" "${NOESIS_SSH_PORT}" "${NOESIS_ORCA_PORT}" \
    "${PROBE_TIMEOUT_SECS}" "$(utc_now)" "${MIRROR_DIR}" <<'PY'
import concurrent.futures
import json
import math
import pathlib
import re
import socket
import subprocess
import sys
from urllib.parse import urlsplit

host, allowed_suffix, ssh_port_s, orca_port_s, timeout_s, checked_at, mirror_dir = sys.argv[1:8]

forbidden_ports = {
    4001, 4002, 5000, 7000, 7496, 7497, 8796, 8798, 9223,
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
}

def parse_strict_port(raw: str, label: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", raw):
        raise ValueError(f"invalid {label}: {raw!r} (expected strict integer 1..65535)")
    port = int(raw)
    if port < 1 or port > 65535:
        raise ValueError(f"invalid {label}: {port} (out of range 1..65535)")
    if port in forbidden_ports:
        raise ValueError(f"{label} uses forbidden broker/CDP/AirPlay/studio port {port}")
    return port

try:
    ssh_port = parse_strict_port(ssh_port_s, "NOESIS_SSH_PORT")
    orca_port = parse_strict_port(orca_port_s, "NOESIS_ORCA_PORT")
    try:
        timeout = float(timeout_s)
    except ValueError as exc:
        raise ValueError(f"invalid NOESIS_PROBE_TIMEOUT_SECS: {timeout_s!r}") from exc
    if not math.isfinite(timeout) or timeout <= 0.0 or timeout > 1.5:
        raise ValueError(
            f"NOESIS_PROBE_TIMEOUT_SECS must be in (0, 1.5] per ADR-0007: {timeout_s!r}"
        )
except ValueError as exc:
    print(f"FAIL-CLOSED: {exc}", file=sys.stderr)
    sys.exit(78)

norm_host = host.strip().lower()
suffix = allowed_suffix.strip().lower()
hostname_re = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
suffix_valid = suffix.startswith(".") and suffix.endswith(".ts.net")

parsed_ok = False
if norm_host and not any(ch.isspace() or ord(ch) < 32 for ch in norm_host) and hostname_re.match(norm_host):
    try:
        sp = urlsplit(f"https://{norm_host}:443/")
        parsed_ok = (sp.hostname or "").lower() == norm_host and sp.username is None and sp.password is None
    except ValueError:
        parsed_ok = False

is_placeholder = parsed_ok and (norm_host == "noesis.example.ts.net" or norm_host.endswith(".example.ts.net"))
is_allowed_host = parsed_ok and (
    (suffix_valid and norm_host.endswith(suffix) and len(norm_host) > len(suffix) and not is_placeholder)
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
        "https_portals": {"caddy_8793": "000", "xerj_9200": "000"},
        "offline_mirror_present": pathlib.Path(mirror_dir).is_dir(),
        "offline_mirror_dir": mirror_dir,
    }
    if is_placeholder:
        doc["hint"] = (
            "Set NOESIS_TAILSCALE_HOST=noesis.<your-tailnet>.ts.net in your shell or fnox "
            "(never in git) to probe SSH :2222 / WSL2 Orca :6768 / XERJ :9200; "
            "for paired WSL2 Orca (:6768, superseding legacy Windows :6770) run 'orca host list --json'."
        )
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
                "--noproxy",
                "*",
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

with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    f_ssh = pool.submit(tcp_check, ssh_port)
    f_orca = pool.submit(tcp_check, orca_port)
    f_caddy = pool.submit(https_code, f"https://{host}:8793/")
    f_xerj = pool.submit(https_code, f"https://{host}:9200/")

    ssh_ok = f_ssh.result()
    orca_ok = f_orca.result()
    caddy = f_caddy.result()
    xerj = f_xerj.result()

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
    },
    "offline_mirror_present": pathlib.Path(mirror_dir).is_dir(),
    "offline_mirror_dir": mirror_dir,
}
print(json.dumps(doc, indent=2))
PY
)"
  probe_rc=$?
  set -e
  if [ "${probe_rc}" -ne 0 ]; then
    exit "${probe_rc}"
  fi
  printf '%s\n' "${probe_json}"
  "${PYTHON_BIN}" -c 'import json, sys; sys.exit(0 if json.loads(sys.argv[1])["online"] else 1)' "${probe_json}"
}

resolve_remote_workspaces_root() {
  validate_ssh_alias "${NOESIS_SSH_HOST}" "NOESIS_SSH_HOST"
  local var
  for var in NOESIS_REPO_ROOT NOESIS_DATA_ROOT NOESIS_MANIFESTS_ROOT; do
    case "${!var}" in
      /*|\~/?*) ;;
      *) die "${var} must be an absolute remote path or ~/path" ;;
    esac
  done
  local primary_path="${NOESIS_REPO_ROOT%/}"
  case "${NOESIS_WORKSPACES_ROOT%/}/" in
    "${primary_path}/"*) die "worktree base must not equal or reside inside NOESIS_REPO_ROOT" ;;
  esac
  local lookup remote_cmd resolved
  # Resolve the Orca project and home on the SSH host. Never expand its settings on the Mac.
  lookup='import json, os, pathlib, re, sqlite3, subprocess, sys
repo, override, job, profile_override, manifests, data, cold = sys.argv[1:]
repo = os.path.expanduser(repo)
cold_roots = set()
for entry in filter(None, cold.split(":")):
    if not entry.startswith("/"):
        sys.exit("NOESIS_COLD_ROOTS entries must be absolute")
    cold_roots |= {pathlib.Path(entry), pathlib.Path(entry).resolve()}
primary = pathlib.Path(repo).resolve()
base = override
nest = False
if not base:
    config_home = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config")
    profile = pathlib.Path(profile_override or os.environ.get("ORCA_USER_DATA_PATH") or config_home / "orca").expanduser()
    if not profile.is_absolute():
        sys.exit("expected an absolute remote Orca profile directory")
    cli = os.environ.get("ORCA_CLI_COMMAND") or "orca-ide"
    def native(*args):
        response = subprocess.run([cli, *args, "--environment", "local", "--json"], check=True,
                                  env={**os.environ, "ORCA_USER_DATA_PATH": str(profile)},
                                  capture_output=True, text=True)
        return json.loads(response.stdout)["result"]
    project = native("repo", "show", "--repo", "path:" + repo)["repo"]
    setups = [row for row in native("project", "setups", "--host", "local")["setups"]
              if row.get("repoId") == project["id"] and row.get("hostId") == "local"
              and row.get("kind") == "git" and row.get("setupState") == "ready"
              and pathlib.Path(row["path"]).resolve() == primary]
    if len(setups) != 1:
        sys.exit("expected one ready Orca setup for the selected remote primary")
    db = profile / "profiles/local-default/profile-state.db"
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
        settings = conn.execute(
            "SELECT json_extract(payload, ?), json_extract(payload, ?) "
            "FROM profile_state_documents WHERE domain=?", ("$.workspaceDir", "$.nestWorkspaces", "settings")
        ).fetchone()
    if not settings or settings[1] not in (0, 1):
        sys.exit("remote Orca workspace settings unavailable")
    base = setups[0].get("worktreeBasePath") or settings[0]
    nest = settings[1]
if not isinstance(base, str) or not base:
    sys.exit("Orca did not report a worktree base; set NOESIS_WORKSPACES_ROOT to the verified remote base")
root = pathlib.Path(base).expanduser()
if not override:
    root = primary / root
    if nest:
        root /= primary.name.removesuffix(".git")
if not root.is_absolute() or not str(root).isprintable():
    sys.exit("expected an absolute remote worktree base or ~/path")
root_alias = root
root = root.resolve()
child = root / job
# The Disk-Z primary stays protected as a cold backup alongside the selected primary.
for protected in (primary, pathlib.Path("/mnt/z/noesis").resolve()):
    if root == protected or protected in root.parents or child == protected or child in protected.parents:
        sys.exit("worktree must not equal or reside inside the production tree")
if child.is_symlink():
    sys.exit("worktree destination is a symbolic link")
# Paths are resolved through symlinks. The mount table also exposes bind mounts and fallbacks,
# so the longest matching target is the mount each operational path will use. Its device and
# FSROOT give the backing location, which identifies same-filesystem bind aliases.
def unescape(field):
    return re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]), field.encode()).decode()
try:
    table = subprocess.run(["findmnt", "-rn", "-o", "TARGET,FSTYPE,MAJ:MIN,FSROOT"], check=True,
                           capture_output=True, text=True).stdout
except (OSError, subprocess.CalledProcessError):
    table = ""
mounts = []
for line in table.splitlines():
    fields = line.split()
    if not fields:
        continue
    target = pathlib.PurePosixPath(unescape(fields[0]))
    if len(fields) == 4 and re.fullmatch(r"\d+:\d+", fields[2]) and unescape(fields[3]).startswith("/"):
        mounts.append((target, fields[1], fields[2], pathlib.PurePosixPath(unescape(fields[3]))))
    else:
        mounts.append((target, None, None, None))  # present but not attributable
def backing(path):
    best = None
    for entry in mounts:
        target = entry[0]
        if (target == path or target in path.parents) and (best is None or len(target.parts) >= len(best[0].parts)):
            best = entry
    if best is None:
        return None, None
    target, kind, dev, fsroot = best
    if kind is None:
        return "unattributable", None
    return kind, (dev, fsroot / path.relative_to(target))
data_alias = pathlib.Path(data).expanduser()
jobs_alias = pathlib.Path(manifests).expanduser() / "jobs"
data_root = data_alias.resolve()
jobs = jobs_alias.resolve()
roles = (("worktree base", root, root_alias), ("primary", primary, pathlib.Path(repo)),
         ("data root", data_root, data_alias), ("jobs directory", jobs, jobs_alias))
# A declared cold root keeps its backup role even when ext4 backs it or it is not mounted.
for label, path, alias in roles:
    for form in (alias, path):
        for cold_root in cold_roots:
            if form == cold_root or cold_root in form.parents:
                sys.exit(f"{label} {form} is inside declared cold root {cold_root}; "
                         "cold backups are never an active launch role")
cold_backing = [(c, backing(c)[1]) for c in sorted(cold_roots)]
for label, path, _alias in roles:
    fstype, ident = backing(path)
    if fstype == "unattributable":
        sys.exit(f"{label} {path} cannot be attributed to a backing device and root; refused as ambiguous")
    if fstype != "ext4":
        found = fstype or "an unverified filesystem"
        sys.exit(f"{label} {path} is on {found}; use a native ext4 path (9p/DrvFs is refused)")
    # Same device and a backing path inside the cold root backing path: a bind alias of the cold tree.
    for cold_root, cold_ident in cold_backing:
        if cold_ident and ident[0] == cold_ident[0] and (ident[1] == cold_ident[1] or cold_ident[1] in ident[1].parents):
            sys.exit(f"{label} {path} is backed by declared cold root {cold_root} "
                     f"(device {ident[0]}, root {ident[1]}); cold backups are never an active launch role")
print(root, primary, jobs, data_root, sep=chr(9))'
  printf -v remote_cmd 'python3 -I -c %q %q %q %q %q %q %q %q' "${lookup}" "${NOESIS_REPO_ROOT}" "${NOESIS_WORKSPACES_ROOT}" "$1" "${NOESIS_ORCA_USER_DATA_PATH:-}" "${NOESIS_MANIFESTS_ROOT}" "${NOESIS_DATA_ROOT}" "${NOESIS_COLD_ROOTS}"
  resolved="$(ssh -n -o BatchMode=yes -o ConnectTimeout=5 -- "${NOESIS_SSH_HOST}" "${remote_cmd}")" || die "cannot resolve remote worktree base"
  local part count=0
  while IFS= read -r part; do
    [[ "${part}" == /* && "${part}" != *[[:cntrl:]]* ]] || die "invalid remote worktree base"
    count=$((count + 1))
  done <<< "${resolved//$'\t'/$'\n'}"
  [ "${count}" -eq 4 ] || die "invalid remote worktree base"
  # Output: worktree base, primary, jobs directory and data root, tab-separated.
  printf '%s\n' "${resolved}"
}

remote_prepare_worktree_cmd() {
  local job_id="$1"
  local base_ref="$2"
  local readonly_flag="$3"
  local norm_ws="$4"
  local primary="$5"
  local norm_repo="${primary%/}"
  if [ "${norm_ws}" = "${norm_repo}" ] || [ "${norm_ws#"${norm_repo}/"}" != "${norm_ws}" ]; then
    die "NOESIS_WORKSPACES_ROOT (${norm_ws}) must not equal or reside inside NOESIS_REPO_ROOT (${norm_repo})"
  fi
  local wt_dir="${norm_ws}/${job_id}"
  local fetch_cmd
  case "${base_ref}" in
    origin/*)
      local remote_branch="${base_ref#origin/}"
      fetch_cmd="$(printf 'git -C %q fetch --quiet origin -- %q' "${primary}" "${remote_branch}")"
      ;;
    *)
      fetch_cmd="$(printf 'git -C %q fetch --quiet origin' "${primary}")"
      ;;
  esac
  if [ "${readonly_flag}" = "1" ]; then
    # Mechanically enforce read-only worktree via chmod -R a-w and fail-closed write-bit verification.
    local ro_verify_py='import os, stat, sys
root = sys.argv[1]
for dp, ds, fs in os.walk(root):
    for p in [dp] + [os.path.join(dp, n) for n in ds + fs]:
        st = os.lstat(p)
        if not stat.S_ISLNK(st.st_mode) and (st.st_mode & 0o222):
            print(f"FAIL-CLOSED: --readonly worktree path retains write bits: {p}", file=sys.stderr)
            sys.exit(78)'
    # shellcheck disable=SC2016 # $(id -u) intentionally expands on the remote Noesis shell
    printf '%s && if [ -d %q ]; then echo %q >&2; exit 1; fi && git -C %q worktree add --detach %q %q && chmod -R a-w %q && if [ "$(id -u)" -ne 0 ] && [ -w %q ]; then echo "FAIL-CLOSED: --readonly worktree remains writable" >&2; exit 78; fi && python3 -c %q %q' \
      "${fetch_cmd}" "${wt_dir}" "error: worktree ${wt_dir} already exists; pass a unique --id" "${primary}" "${wt_dir}" "${base_ref}" "${wt_dir}" "${wt_dir}" "${ro_verify_py}" "${wt_dir}"
  else
    local branch="mac-dispatch/${job_id}"
    printf '%s && if [ -d %q ]; then echo %q >&2; exit 1; fi && git -C %q worktree add -B %q %q %q' \
      "${fetch_cmd}" "${wt_dir}" "error: worktree ${wt_dir} already exists; pass a unique --id" "${primary}" "${branch}" "${wt_dir}" "${base_ref}"
  fi
}

build_readonly_runtime_guard() {
  local readonly_flag="$1"
  local wt_dir="$2"
  if [ "${readonly_flag}" != "1" ]; then
    return 0
  fi
  # Fail closed inside the job shell before running user --cmd if worktree is unexpectedly writable.
  # shellcheck disable=SC2016 # $(id -u) intentionally expands on the remote Noesis shell
  printf 'if [ "$(id -u)" -ne 0 ] && [ -w %q ]; then echo "FAIL-CLOSED: --readonly worktree is writable" >&2; exit 78; fi; if ( : > %q/.noesis_ro_probe ) 2>/dev/null; then rm -f %q/.noesis_ro_probe; if [ "$(id -u)" -ne 0 ]; then echo "FAIL-CLOSED: --readonly worktree write probe succeeded" >&2; exit 78; fi; fi; ' \
    "${wt_dir}" "${wt_dir}" "${wt_dir}"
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
  validate_base_ref "${base_ref}"
  assert_zero_mac_broker_ports
  ensure_python

  local resolved ws_root primary log_dir data_root
  resolved="$(resolve_remote_workspaces_root "${job_id}")" || return 1
  IFS=$'\t' read -r ws_root primary log_dir data_root <<< "${resolved}"
  local wt_dir="${ws_root}/${job_id}"
  local log_file="${log_dir}/${job_id}.log"
  local unit="tier0-job-${job_id}"
  local prep_cmd ro_guard
  prep_cmd="$(remote_prepare_worktree_cmd "${job_id}" "${base_ref}" "${readonly_flag}" "${ws_root}" "${primary}")" || return 1
  ro_guard="$(build_readonly_runtime_guard "${readonly_flag}" "${wt_dir}")"

  local inner_script
  # shellcheck disable=SC2016 # $HOME intentionally expands on the remote Noesis WSL2 shell
  inner_script="$(printf 'export PATH="$HOME/noesis/.venv/bin:$HOME/.local/share/mise/shims:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" UV_PROJECT_ENVIRONMENT="$HOME/noesis/.venv" FNOX_AGE_KEY_FILE="$HOME/.config/fnox/age.txt" TIER0_DATA_ROOT=%q MLFLOW_TRACKING_URI="http://127.0.0.1:5000" XERJ_URL="http://127.0.0.1:9200" PYTHONDONTWRITEBYTECODE=1 NOESIS_JOB_READONLY=%q; %s%s' "${data_root}" "${readonly_flag}" "${ro_guard}" "${job_cmd}")"

  local remote_cmd
  remote_cmd="$(printf 'set -euo pipefail; mkdir -p %q %q; %s; systemd-run --user --unit=%q --working-directory=%q -p MemoryHigh=%q -p MemoryMax=%q -p CPUQuota=%q -p Nice=10 -p StandardOutput=append:%q -p StandardError=inherit -- bash -lc %q; systemctl --user show %q --property=Id,ActiveState,SubState,MainPID' \
    "${ws_root}" "${log_dir}" "${prep_cmd}" "${unit}" "${wt_dir}" \
    "${mem_high}" "${mem_max}" "${cpu_quota}" "${log_file}" "${inner_script}" "${unit}")"

  validate_ssh_alias "${NOESIS_SSH_HOST}" "NOESIS_SSH_HOST"
  ssh -n -o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -- "${NOESIS_SSH_HOST}" "${remote_cmd}"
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
  validate_base_ref "${base_ref}"
  assert_zero_mac_broker_ports
  ensure_python

  local resolved ws_root primary log_dir data_root
  resolved="$(resolve_remote_workspaces_root "${job_id}")" || return 1
  IFS=$'\t' read -r ws_root primary log_dir data_root <<< "${resolved}"
  local wt_dir="${ws_root}/${job_id}"
  local done_file="${log_dir}/${job_id}.tmux.done"
  local sess="job-${job_id}"
  local prep_cmd ro_guard remote_cmd
  prep_cmd="$(remote_prepare_worktree_cmd "${job_id}" "${base_ref}" "${readonly_flag}" "${ws_root}" "${primary}")" || return 1
  ro_guard="$(build_readonly_runtime_guard "${readonly_flag}" "${wt_dir}")"

  # Build single-quoted POSIX shlex layers so $HOME, $rc, and $(date ...) expand ONLY inside the inner bash.
  remote_cmd="$("${PYTHON_BIN}" - \
    "${ws_root}" "${log_dir}" "${prep_cmd}" "${sess}" "${wt_dir}" \
    "${readonly_flag}" "${ro_guard}" "${job_cmd}" "${done_file}" "${data_root}" <<'PY'
import shlex, sys

ws_root, log_dir, prep_cmd, sess, wt_dir, ro_flag, ro_guard, job_cmd, done_file, data_root = sys.argv[1:11]
inner_script = (
    'export PATH="$HOME/noesis/.venv/bin:$HOME/.local/share/mise/shims:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" '
    'UV_PROJECT_ENVIRONMENT="$HOME/noesis/.venv" '
    'FNOX_AGE_KEY_FILE="$HOME/.config/fnox/age.txt" '
    f'TIER0_DATA_ROOT={shlex.quote(data_root)} '
    'MLFLOW_TRACKING_URI="http://127.0.0.1:5000" '
    'XERJ_URL="http://127.0.0.1:9200" '
    'PYTHONDONTWRITEBYTECODE=1 '
    f'NOESIS_JOB_READONLY={shlex.quote(ro_flag)}; '
    f'{ro_guard}'
    'set +e; '
    f'bash -c {shlex.quote(job_cmd)}; '
    'rc=$?; '
    f'printf "exit_code=%s finished_utc=%s\\n" "$rc" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > {shlex.quote(done_file)}; '
    'exit "$rc"'
)
tmux_shell_cmd = f"bash -lc {shlex.quote(inner_script)}"
remote_cmd = (
    f"set -euo pipefail; mkdir -p {shlex.quote(ws_root)} {shlex.quote(log_dir)}; "
    f"{prep_cmd}; "
    f"if tmux has-session -t {shlex.quote(sess)} 2>/dev/null; then "
    f"echo {shlex.quote(f'tmux session {sess} already exists')} >&2; exit 1; fi; "
    f"tmux new-session -d -s {shlex.quote(sess)} -c {shlex.quote(wt_dir)} {shlex.quote(tmux_shell_cmd)}; "
    f"echo {shlex.quote(f'started tmux session={sess} worktree={wt_dir}')}"
)
print(remote_cmd)
PY
)"

  validate_ssh_alias "${NOESIS_SSH_HOST}" "NOESIS_SSH_HOST"
  ssh -n -o BatchMode=yes -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -- "${NOESIS_SSH_HOST}" "${remote_cmd}"
}

cmd_portal_tunnel() {
  local action="${1:-status}"
  local inspected_ports=""
  validate_ssh_alias "${NOESIS_PORTAL_HOST}" "NOESIS_PORTAL_HOST"
  case "${action}" in
    start)
      assert_zero_mac_broker_ports
      inspected_ports="$(assert_portal_tunnel_ssh_config_safe)"
      mkdir -p "${HOME}/.ssh"
      if ssh -S "${TUNNEL_CTL}" -O check -- "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        printf 'portal-tunnel already active (%s)\n' "${TUNNEL_CTL}"
        return 0
      fi
      if [ -n "${NOESIS_SSH_CONFIG_FILE:-}" ]; then
        ssh -F "${NOESIS_SSH_CONFIG_FILE}" -M -S "${TUNNEL_CTL}" -fN -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -- "${NOESIS_PORTAL_HOST}"
      else
        ssh -M -S "${TUNNEL_CTL}" -fN -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=5 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -- "${NOESIS_PORTAL_HOST}"
      fi
      printf 'portal-tunnel started: http://127.0.0.1:{%s}\n' "${inspected_ports}"
      ;;
    stop)
      if ssh -S "${TUNNEL_CTL}" -O check -- "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        ssh -S "${TUNNEL_CTL}" -O exit -- "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1 || true
        printf 'portal-tunnel stopped\n'
      else
        printf 'portal-tunnel not running\n'
      fi
      ;;
    status)
      if ssh -S "${TUNNEL_CTL}" -O check -- "${NOESIS_PORTAL_HOST}" >/dev/null 2>&1; then
        inspected_ports="$(assert_portal_tunnel_ssh_config_safe 2>/dev/null || true)"
        printf 'portal-tunnel=active control=%s ports=%s\n' "${TUNNEL_CTL}" "${inspected_ports:-unknown}"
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

# Atomically record a failed attempt as the effective receipt: offline, or a writer error after
# transfer. The prior receipt is kept inside it, and a last verified publication is carried only
# for the same endpoint and publisher identity.
write_failure_receipt() {
  "${PYTHON_BIN}" - "$(utc_now)" "${NOESIS_SSH_HOST}:${NOESIS_MANIFESTS_ROOT}" "${MIRROR_DIR}" "${MIRROR_MAX_MANIFEST_SIZE}" "${MIRROR_MAX_TEARSHEET_SIZE}" "$1" "$2" "${NOESIS_MIRROR_SOURCE_ID}" <<'PY'
import hashlib, json, os, pathlib, re, sys, tempfile
from datetime import datetime, timezone

RECEIPT_SCHEMA = "mac-sota.noesis-mirror-receipt.v3"
PUBLICATION_SCHEMA = "noesis.mirror-publication.v1"
ATTESTATION = "mirror_publication.json"
EXPECTED = [
    "native_dashboard_manifest.json",
    "h111_prewall_dossier.json",
    "h112_prewall_dossier.json",
    "h113_prewall_dossier.json",
    "h114_prewall_dossier.json",
    "persymbol_e2e_2020_2026_manifest.json",
]

def atomic_write_text(path: pathlib.Path, content: str, mode: int = 0o600) -> None:
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(path.parent), prefix=f".{path.name}.",
            suffix=".tmp", delete=False,
        ) as fh:
            tmp_path = pathlib.Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

def parse_utc(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", raw):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None

def read_prior(receipt_p: pathlib.Path, src: str, source_id: str):
    """Return the prior receipt and its last verified success for this endpoint and publisher."""
    try:
        prior = json.loads(receipt_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None, None
    if not isinstance(prior, dict):
        return None, None, None
    prior.pop("previous_receipt", None)
    schema = prior.get("receipt_schema") or "legacy-unverified"
    last = None
    verified = prior.get("last_verified_publication") or {}
    if schema == RECEIPT_SCHEMA and prior.get("source") == src and verified.get("source_id") == source_id:
        last = prior.get("last_successful_synced_at_utc")
    return prior, schema, last

# One bounded copy of the last verified receipt: member identities, digests, row counts and the
# publication and transfer metadata. It never contains history, so it cannot nest.
SNAPSHOT_KEYS = ("source", "synced_at_utc", "publication", "expected_key_manifests",
                 "key_manifests_current", "manifest_sha256", "manifest_rows", "tearsheets_mirrored")

def verified_snapshot(doc):
    publication = doc.get("publication") or {}
    if not (doc.get("receipt_schema") == RECEIPT_SCHEMA and doc.get("online") is True
            and publication.get("verified") is True and doc.get("manifest_sha256")):
        return None
    return {key: doc.get(key) for key in SNAPSHOT_KEYS}

def carried_snapshot(prior, src, source_id, last):
    """Carry the last verified receipt for this endpoint and publisher; never invent one."""
    if not prior or last is None:
        return None
    snapshot = prior.get("last_verified_receipt") or verified_snapshot(prior)
    if (not isinstance(snapshot, dict) or snapshot.get("source") != src
            or (snapshot.get("publication") or {}).get("source_id") != source_id):
        return None
    return {key: snapshot.get(key) for key in SNAPSHOT_KEYS}
ts, src, mdir, max_m, max_t, problem, reachable, source_id = sys.argv[1:9]
mdir_root = pathlib.Path(mdir)
mdir_p = mdir_root / "manifests"
present = [name for name in EXPECTED if (mdir_p / name).is_file() and not (mdir_p / name).is_symlink()]
persym_glob = (
    sorted(p.name for p in mdir_p.glob("persymbol_e2e*manifest*.json") if p.is_file() and not p.is_symlink())
    if mdir_p.is_dir()
    else []
)
receipt_p = mdir_root / "mirror_receipt.json"
prior, prior_schema, last_sync_ts = read_prior(receipt_p, src, source_id)
prior_verified = last_sync_ts is not None
# The receipt always states the effective result. A verified receipt for this same source is
# kept inside it as the last verified publication; any other prior receipt is kept as history.
offline_doc = {
    "receipt_schema": RECEIPT_SCHEMA,
    "synced_at_utc": ts,
    "source": src,
    "mirror_dir": mdir,
    "transport_reachable": reachable == "true",
    "online": False,
    "preserved_last_sync_receipt": prior_verified,
    "prior_receipt_schema": prior_schema,
    "last_successful_synced_at_utc": last_sync_ts,
    "publication": {"verified": False, "problem": problem, "source_id": source_id},
    "last_verified_publication": (prior or {}).get("last_verified_publication") if prior_verified else None,
    "last_verified_receipt": carried_snapshot(prior, src, source_id, last_sync_ts),
    "max_manifest_size": max_m,
    "max_tearsheet_size": max_t,
    "manifests_ok": False,
    "manifests_rc": 1,
    "tearsheets_ok": False,
    "tearsheets_rc": 1,
    "expected_key_manifests": EXPECTED,
    "key_manifests_present": present,
    "key_manifests_current": [],
    "key_manifests_stale": present,
    "persymbol_e2e_manifests_present": persym_glob,
    "previous_receipt": {k: v for k, v in prior.items() if k != "last_verified_receipt"} if prior else None,
}
rendered = json.dumps(offline_doc) + "\n"
if reachable != "true":
    atomic_write_text(mdir_root / "last_offline_probe.json", rendered, 0o600)
atomic_write_text(receipt_p, rendered, 0o600)
sys.stdout.write(rendered)
PY
}

cmd_sync_mirror() {
  ensure_python
  validate_ssh_alias "${NOESIS_SSH_HOST}" "NOESIS_SSH_HOST"
  validate_size_spec "${MIRROR_MAX_MANIFEST_SIZE}" "NOESIS_MIRROR_MAX_MANIFEST_SIZE"
  validate_size_spec "${MIRROR_MAX_TEARSHEET_SIZE}" "NOESIS_MIRROR_MAX_TEARSHEET_SIZE"
  mkdir -p "${MIRROR_DIR}/manifests" "${MIRROR_DIR}/tearsheets"
  chmod 700 "${MIRROR_DIR}"
  local probe_rc=0
  cmd_probe >/dev/null 2>&1 || probe_rc=$?
  if [ "${probe_rc}" -eq 78 ]; then
    cmd_probe >/dev/null
    return 78
  fi
  if [ "${probe_rc}" -ne 0 ]; then
    write_failure_receipt transport-unreachable false
    printf 'WARN: Noesis unreachable during sync-mirror probe; offline cache unchanged\n' >&2
    return 1
  fi
  local manifests_rc=0 tearsheets_rc=0 pretransfer_rejected="" stage_dir writer_rc=0
  case "${NOESIS_MIRROR_MAX_AGE_HOURS}" in
    ""|0*|*[!0-9]*) die "NOESIS_MIRROR_MAX_AGE_HOURS must be a positive integer" ;;
  esac
  # A source inside a declared cold root is a historical backup read; its age still governs.
  local source_role="active" cold_root
  local IFS_SAVE="${IFS}"
  IFS=":"
  for cold_root in ${NOESIS_COLD_ROOTS}; do
    case "${NOESIS_MANIFESTS_ROOT%/}/" in "${cold_root%/}/"*) source_role="cold-backup" ;; esac
  done
  IFS="${IFS_SAVE}"
  # rsync and scp read remote paths relative to the WSL account's home, so ~/x becomes x.
  local remote_manifests="${NOESIS_MANIFESTS_ROOT}"
  case "${remote_manifests}" in \~/*) remote_manifests="${remote_manifests#\~/}" ;; esac
  # Each run lands in an empty stage, so only members delivered by this transfer count as current.
  stage_dir="$("${PYTHON_BIN}" -c 'import sys, tempfile; print(tempfile.mkdtemp(prefix=".sync-stage.", dir=sys.argv[1]))' "${MIRROR_DIR}")"
  mkdir -p "${stage_dir}/manifests" "${stage_dir}/tearsheets"
  if command -v rsync >/dev/null 2>&1; then
    set +e
    rsync -rz --no-links --timeout=10 --max-size="${MIRROR_MAX_MANIFEST_SIZE}" \
      -e "ssh -o BatchMode=yes -o ConnectTimeout=5" \
      --include='native_dashboard_manifest.json' \
      --include='h111_prewall_dossier.json' \
      --include='h112_prewall_dossier.json' \
      --include='h113_prewall_dossier.json' \
      --include='h114_prewall_dossier.json' \
      --include='persymbol_e2e*.json' \
      --include='mirror_publication.json' \
      --exclude='*' \
      -- "${NOESIS_SSH_HOST}:${remote_manifests}/" "${stage_dir}/manifests/"
    manifests_rc=$?
    rsync -rz --no-links --timeout=10 --max-size="${MIRROR_MAX_TEARSHEET_SIZE}" \
      -e "ssh -o BatchMode=yes -o ConnectTimeout=5" \
      --include='*.html' --exclude='*' \
      -- "${NOESIS_SSH_HOST}:${remote_manifests}/tearsheets/" "${stage_dir}/tearsheets/"
    tearsheets_rc=$?
    set -e
  else
    local remote_inspect_cmd inspect_out="" inspect_rc=0
    remote_inspect_cmd="$("${PYTHON_BIN}" - "${NOESIS_MANIFESTS_ROOT}" "${MIRROR_MAX_MANIFEST_SIZE}" "${MIRROR_MAX_TEARSHEET_SIZE}" <<'PY'
import re, shlex, sys

root, max_m, max_t = sys.argv[1:4]

def parse_size_bytes(spec: str) -> int:
    m = re.match(r"^(\d+)([kKmMgGbB]?)$", spec.strip())
    if not m:
        return 10 * 1024 * 1024
    num = int(m.group(1))
    unit = m.group(2).lower()
    mult = {"": 1, "b": 1, "k": 1024, "m": 1024 * 1024, "g": 1024 * 1024 * 1024}[unit]
    return num * mult

max_m_b = parse_size_bytes(max_m)
max_t_b = parse_size_bytes(max_t)
remote_py = (
    "import os, re, stat, sys\n"
    "root, max_mb, max_tb = os.path.expanduser(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])\n"
    "safe_re = re.compile(r'^[a-zA-Z0-9._-]+$')\n"
    "fixed = [\n"
    "    'native_dashboard_manifest.json',\n"
    "    'h111_prewall_dossier.json',\n"
    "    'h112_prewall_dossier.json',\n"
    "    'h113_prewall_dossier.json',\n"
    "    'h114_prewall_dossier.json',\n"
    "    'mirror_publication.json',\n"
    "]\n"
    "persym = []\n"
    "if os.path.isdir(root) and not os.path.islink(root):\n"
    "    for fn in sorted(os.listdir(root)):\n"
    "        if fn.startswith('persymbol_e2e') and fn.endswith('.json') and safe_re.match(fn) and not fn.startswith('-'):\n"
    "            persym.append(fn)\n"
    "if 'persymbol_e2e_2020_2026_manifest.json' not in persym:\n"
    "    persym.append('persymbol_e2e_2020_2026_manifest.json')\n"
    "seen = set()\n"
    "for fn in fixed + persym:\n"
    "    if fn in seen:\n"
    "        continue\n"
    "    seen.add(fn)\n"
    "    p = os.path.join(root, fn)\n"
    "    try:\n"
    "        st = os.lstat(p)\n"
    "    except FileNotFoundError:\n"
    "        print(f'M\\tMISSING\\t{fn}\\t0')\n"
    "        continue\n"
    "    if stat.S_ISLNK(st.st_mode):\n"
    "        print(f'M\\tSYMLINK\\t{fn}\\t0')\n"
    "    elif not stat.S_ISREG(st.st_mode):\n"
    "        print(f'M\\tNONREGULAR\\t{fn}\\t0')\n"
    "    elif st.st_size > max_mb:\n"
    "        print(f'M\\tOVERSIZED\\t{fn}\\t{st.st_size}')\n"
    "    else:\n"
    "        print(f'M\\tOK\\t{fn}\\t{st.st_size}')\n"
    "tdir = os.path.join(root, 'tearsheets')\n"
    "if os.path.isdir(tdir) and not os.path.islink(tdir):\n"
    "    for fn in sorted(os.listdir(tdir)):\n"
    "        if not fn.endswith('.html') or not safe_re.match(fn) or fn.startswith('-'):\n"
    "            continue\n"
    "        p = os.path.join(tdir, fn)\n"
    "        st = os.lstat(p)\n"
    "        if stat.S_ISLNK(st.st_mode):\n"
    "            print(f'T\\tSYMLINK\\t{fn}\\t0')\n"
    "        elif not stat.S_ISREG(st.st_mode):\n"
    "            print(f'T\\tNONREGULAR\\t{fn}\\t0')\n"
    "        elif st.st_size > max_tb:\n"
    "            print(f'T\\tOVERSIZED\\t{fn}\\t{st.st_size}')\n"
    "        else:\n"
    "            print(f'T\\tOK\\t{fn}\\t{st.st_size}')\n"
)
print(f"python3 -c {shlex.quote(remote_py)} {shlex.quote(root)} {max_m_b} {max_t_b}")
PY
)"
    set +e
    inspect_out="$(ssh -n -o BatchMode=yes -o ConnectTimeout=5 -- "${NOESIS_SSH_HOST}" "${remote_inspect_cmd}")"
    inspect_rc=$?
    set -e
    if [ "${inspect_rc}" -ne 0 ]; then
      manifests_rc="${inspect_rc}"
      tearsheets_rc="${inspect_rc}"
    else
      local seen_manifest_rows=0 kind status fname _fsize copy_rc
      while IFS=$'\t' read -r kind status fname _fsize; do
        [ -n "${kind}" ] || continue
        case "${fname}" in
          ""|-*|*/*|*..*|*[^a-zA-Z0-9._-]*)
            if [ "${kind}" = "M" ]; then manifests_rc=1; fi
            if [ "${kind}" = "T" ]; then tearsheets_rc=1; fi
            continue
            ;;
        esac
        if [ "${kind}" = "M" ]; then
          seen_manifest_rows=1
          case "${status}" in
            OK)
              set +e
              scp -q -o BatchMode=yes -o ConnectTimeout=5 -- \
                "${NOESIS_SSH_HOST}:${remote_manifests}/${fname}" "${stage_dir}/manifests/${fname}"
              copy_rc=$?
              set -e
              if [ "${copy_rc}" -ne 0 ]; then
                manifests_rc="${copy_rc}"
              fi
              ;;
            SYMLINK)
              pretransfer_rejected="${pretransfer_rejected:+${pretransfer_rejected},}symlink:${fname}"
              manifests_rc=1
              ;;
            OVERSIZED)
              pretransfer_rejected="${pretransfer_rejected:+${pretransfer_rejected},}oversized:${fname}"
              manifests_rc=1
              ;;
            *)
              manifests_rc=1
              ;;
          esac
        elif [ "${kind}" = "T" ]; then
          case "${status}" in
            OK)
              set +e
              scp -q -o BatchMode=yes -o ConnectTimeout=5 -- \
                "${NOESIS_SSH_HOST}:${remote_manifests}/tearsheets/${fname}" "${stage_dir}/tearsheets/${fname}"
              copy_rc=$?
              set -e
              if [ "${copy_rc}" -ne 0 ]; then
                tearsheets_rc="${copy_rc}"
              fi
              ;;
            SYMLINK)
              pretransfer_rejected="${pretransfer_rejected:+${pretransfer_rejected},}symlink:${fname}"
              tearsheets_rc=1
              ;;
            OVERSIZED)
              pretransfer_rejected="${pretransfer_rejected:+${pretransfer_rejected},}oversized:${fname}"
              tearsheets_rc=1
              ;;
            *)
              tearsheets_rc=1
              ;;
          esac
        fi
      done <<EOF
${inspect_out}
EOF
      if [ "${seen_manifest_rows}" -eq 0 ]; then
        manifests_rc=1
      fi
    fi
  fi
  "${PYTHON_BIN}" - "$(utc_now)" "${NOESIS_SSH_HOST}:${NOESIS_MANIFESTS_ROOT}" "${MIRROR_DIR}" "${manifests_rc}" "${tearsheets_rc}" "${MIRROR_MAX_MANIFEST_SIZE}" "${MIRROR_MAX_TEARSHEET_SIZE}" "${pretransfer_rejected}" "${stage_dir}" "${NOESIS_MIRROR_SOURCE_ID}" "${NOESIS_MIRROR_MAX_AGE_HOURS}" "${source_role}" <<'PY' || writer_rc=$?
import hashlib, json, os, pathlib, re, sys, tempfile
from datetime import datetime, timezone

RECEIPT_SCHEMA = "mac-sota.noesis-mirror-receipt.v3"
PUBLICATION_SCHEMA = "noesis.mirror-publication.v1"
ATTESTATION = "mirror_publication.json"
EXPECTED = [
    "native_dashboard_manifest.json",
    "h111_prewall_dossier.json",
    "h112_prewall_dossier.json",
    "h113_prewall_dossier.json",
    "h114_prewall_dossier.json",
    "persymbol_e2e_2020_2026_manifest.json",
]

def atomic_write_text(path: pathlib.Path, content: str, mode: int = 0o600) -> None:
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(path.parent), prefix=f".{path.name}.",
            suffix=".tmp", delete=False,
        ) as fh:
            tmp_path = pathlib.Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

def parse_utc(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", raw):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None

def read_prior(receipt_p: pathlib.Path, src: str, source_id: str):
    """Return the prior receipt and its last verified success for this endpoint and publisher."""
    try:
        prior = json.loads(receipt_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None, None
    if not isinstance(prior, dict):
        return None, None, None
    prior.pop("previous_receipt", None)
    schema = prior.get("receipt_schema") or "legacy-unverified"
    last = None
    verified = prior.get("last_verified_publication") or {}
    if schema == RECEIPT_SCHEMA and prior.get("source") == src and verified.get("source_id") == source_id:
        last = prior.get("last_successful_synced_at_utc")
    return prior, schema, last

# One bounded copy of the last verified receipt: member identities, digests, row counts and the
# publication and transfer metadata. It never contains history, so it cannot nest.
SNAPSHOT_KEYS = ("source", "synced_at_utc", "publication", "expected_key_manifests",
                 "key_manifests_current", "manifest_sha256", "manifest_rows", "tearsheets_mirrored")

def verified_snapshot(doc):
    publication = doc.get("publication") or {}
    if not (doc.get("receipt_schema") == RECEIPT_SCHEMA and doc.get("online") is True
            and publication.get("verified") is True and doc.get("manifest_sha256")):
        return None
    return {key: doc.get(key) for key in SNAPSHOT_KEYS}

def carried_snapshot(prior, src, source_id, last):
    """Carry the last verified receipt for this endpoint and publisher; never invent one."""
    if not prior or last is None:
        return None
    snapshot = prior.get("last_verified_receipt") or verified_snapshot(prior)
    if (not isinstance(snapshot, dict) or snapshot.get("source") != src
            or (snapshot.get("publication") or {}).get("source_id") != source_id):
        return None
    return {key: snapshot.get(key) for key in SNAPSHOT_KEYS}
ts, src, mdir, mrc_s, trc_s, max_m, max_t, pre_rej_raw, stage = sys.argv[1:10]
source_id, max_age_hours_s, source_role = sys.argv[10:13]
mrc = int(mrc_s)
trc = int(trc_s)

def parse_size_bytes(spec: str) -> int:
    m = re.match(r"^(\d+)([kKmMgGbB]?)$", spec.strip())
    if not m:
        return 10 * 1024 * 1024
    num = int(m.group(1))
    unit = m.group(2).lower()
    mult = {"": 1, "b": 1, "k": 1024, "m": 1024 * 1024, "g": 1024 * 1024 * 1024}[unit]
    return num * mult

def enforce_bounds(directory: pathlib.Path, max_bytes: int) -> list[str]:
    pruned = []
    if not directory.is_dir():
        return pruned
    for p in sorted(directory.iterdir()):
        if p.is_symlink():
            p.unlink(missing_ok=True)
            pruned.append(f"symlink:{p.name}")
        elif p.is_file() and p.stat().st_size > max_bytes:
            p.unlink(missing_ok=True)
            pruned.append(f"oversized:{p.name}")
    return pruned

mdir_root = pathlib.Path(mdir)
mdir_p = mdir_root / "manifests"
tdir_p = mdir_root / "tearsheets"
stage_p = pathlib.Path(stage)
receipt_p = mdir_root / "mirror_receipt.json"
prior, _prior_schema, prior_last_sync = read_prior(receipt_p, src, source_id)

max_m_b = parse_size_bytes(max_m)
max_t_b = parse_size_bytes(max_t)
pruned_stage = enforce_bounds(stage_p / "manifests", max_m_b) + enforce_bounds(stage_p / "tearsheets", max_t_b)
pruned_m = enforce_bounds(mdir_p, max_m_b)
pruned_t = enforce_bounds(tdir_p, max_t_b)
pre_rejected = [tok for tok in pre_rej_raw.split(",") if tok]
all_pruned = sorted(set(pre_rejected + pruned_stage + pruned_m + pruned_t))

# The producer's attestation binds this run to a source, a generation and per-member digests.
now = parse_utc(ts)
publication = {"verified": False, "problem": None, "source_id": None, "generation": None,
               "produced_at_utc": None, "age_seconds": None, "source_role": source_role}
members = {}
attestation_p = stage_p / "manifests" / ATTESTATION
try:
    attested = json.loads(attestation_p.read_bytes()) if attestation_p.is_file() else None
except ValueError:
    attested = "invalid"
attestation_p.unlink(missing_ok=True)
if attested is None:
    publication["problem"] = "attestation-missing"
elif not isinstance(attested, dict) or attested.get("schema") != PUBLICATION_SCHEMA or not isinstance(attested.get("members"), dict):
    publication["problem"] = "attestation-invalid"
else:
    produced = parse_utc(attested.get("produced_at_utc"))
    publication.update(source_id=attested.get("source_id"), generation=attested.get("generation"),
                       produced_at_utc=attested.get("produced_at_utc"))
    if produced is not None and now is not None:
        publication["age_seconds"] = int((now - produced).total_seconds())
    if attested.get("source_id") != source_id:
        publication["problem"] = "source-mismatch"
    elif not isinstance(attested.get("generation"), str) or not attested["generation"]:
        publication["problem"] = "generation-missing"
    elif produced is None or now is None or publication["age_seconds"] < -300:
        publication["problem"] = "produced-at-invalid"
    elif publication["age_seconds"] > int(max_age_hours_s) * 3600:
        publication["problem"] = "publication-stale"
    else:
        members = attested["members"]

def staged_files(directory: pathlib.Path) -> list[pathlib.Path]:
    if not directory.is_dir():
        return []
    return [p for p in sorted(directory.iterdir()) if p.is_file() and not p.is_symlink()]

# Promote only valid JSON whose digest the producer attested for this generation.
current_digests = {}
current_rows = {}
invalid = []
unattested = []
for staged in staged_files(stage_p / "manifests"):
    payload = staged.read_bytes()
    try:
        json.loads(payload)
    except ValueError:
        invalid.append(staged.name)
        continue
    digest = hashlib.sha256(payload).hexdigest()
    claim = members.get(staged.name)
    rows = claim.get("rows") if isinstance(claim, dict) else None
    if not isinstance(claim, dict) or claim.get("sha256") != digest or not isinstance(rows, int) or isinstance(rows, bool) or rows < 0:
        unattested.append(staged.name)
        continue
    os.chmod(staged, 0o600)
    os.replace(staged, mdir_p / staged.name)
    current_digests[staged.name] = digest
    current_rows[staged.name] = rows
tearsheets_mirrored = []
for staged in staged_files(stage_p / "tearsheets"):
    os.chmod(staged, 0o600)
    os.replace(staged, tdir_p / staged.name)
    tearsheets_mirrored.append(staged.name)

present = [name for name in EXPECTED if (mdir_p / name).is_file() and not (mdir_p / name).is_symlink()]
current = [name for name in EXPECTED if name in current_digests]
missing = [name for name in EXPECTED if name not in current_digests]
stale = [name for name in present if name not in current_digests]
if publication["problem"] is None and missing:
    publication["problem"] = "members-unattested-or-missing"
publication["verified"] = publication["problem"] is None
persym_glob = (
    sorted(p.name for p in mdir_p.glob("persymbol_e2e*manifest*.json") if p.is_file() and not p.is_symlink())
    if mdir_p.is_dir()
    else []
)
downgraded = mrc == 0 and bool(missing or invalid or not publication["verified"])
if downgraded:
    mrc = 1
sync_ok = (mrc == 0 and trc == 0)
last_success_ts = ts if sync_ok else prior_last_sync

doc = {
    "receipt_schema": RECEIPT_SCHEMA,
    "synced_at_utc": ts,
    "source": src,
    "mirror_dir": mdir,
    "transport_reachable": True,
    "online": sync_ok,
    "last_successful_synced_at_utc": last_success_ts,
    "publication": publication,
    "last_verified_publication": publication if sync_ok else (
        (prior or {}).get("last_verified_publication") if prior_last_sync else None
    ),
    "max_manifest_size": max_m,
    "max_tearsheet_size": max_t,
    "manifests_ok": mrc == 0,
    "manifests_rc": mrc,
    "tearsheets_ok": trc == 0,
    "tearsheets_rc": trc,
    "oversized_or_symlink_pruned": all_pruned,
    "expected_key_manifests": EXPECTED,
    "key_manifests_present": present,
    "key_manifests_current": current,
    "key_manifests_missing": missing,
    "key_manifests_stale": stale,
    "invalid_manifests": sorted(invalid),
    "unattested_manifests": sorted(unattested),
    "manifest_sha256": dict(sorted(current_digests.items())),
    "manifest_rows": dict(sorted(current_rows.items())),
    "persymbol_e2e_manifests_present": persym_glob,
    "tearsheets_mirrored": tearsheets_mirrored,
}
doc["last_verified_receipt"] = (
    verified_snapshot(doc) if sync_ok else carried_snapshot(prior, src, source_id, prior_last_sync)
)
rendered = json.dumps(doc) + "\n"
atomic_write_text(receipt_p, rendered, 0o600)
sys.stdout.write(rendered)
sys.exit(10 if downgraded else 0)
PY
  rm -rf -- "${stage_dir}"
  case "${writer_rc}" in
    0) ;;
    10) manifests_rc=1 ;;
    *)
      write_failure_receipt writer-error true >/dev/null
      printf 'error: mirror receipt writer failed (rc=%s); recorded as the effective receipt\n' "${writer_rc}" >&2
      return 1
      ;;
  esac
  if [ "${manifests_rc}" -ne 0 ]; then
    printf 'WARN: manifests sync failed (rc=%s); offline manifests may be stale\n' "${manifests_rc}" >&2
    return "${manifests_rc}"
  fi
  if [ "${tearsheets_rc}" -ne 0 ]; then
    printf 'WARN: tearsheets sync failed (rc=%s); offline tearsheets may be stale\n' "${tearsheets_rc}" >&2
    return "${tearsheets_rc}"
  fi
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
  validate_base_ref "${base_ref}"
  ensure_python
  mkdir -p "${QUEUE_DIR}"
  chmod 700 "${QUEUE_DIR}"
  local lock_file="${QUEUE_DIR}/.queue.lock"
  "${PYTHON_BIN}" - "${lock_file}" "${PENDING_QUEUE}" "${job_id}" "${kind}" "${base_ref}" "${readonly_flag}" "${job_cmd}" "$(utc_now)" <<'PY'
import fcntl, json, os, sys
lock_path, qpath, jid, kind, base_ref, ro, cmd, ts = sys.argv[1:9]
if any("\n" in v or "\r" in v for v in (jid, kind, base_ref, cmd)):
    print("error: queue-add --cmd must not contain newline or carriage-return characters", file=sys.stderr)
    sys.exit(1)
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
    os.chmod(lock_path, 0o600)
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        with open(qpath, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, allow_nan=False) + "\n")
            f.flush()
        os.chmod(qpath, 0o600)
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
  ensure_python
  "${PYTHON_BIN}" - "${PENDING_QUEUE}" <<'PY'
import json, sys
rows = []
for line in open(sys.argv[1], encoding="utf-8"):
    if not line.strip():
        continue
    try:
        rows.append(json.loads(line))
    except json.JSONDecodeError:
        rows.append({"corrupt_raw_line": line.strip()[:200]})
print(json.dumps(rows, indent=2))
PY
}

remove_pending_line_atomic() {
  local lock_path="$1"
  local pending_path="$2"
  local target_line="$3"
  "${PYTHON_BIN}" - "${lock_path}" "${pending_path}" "${target_line}" <<'PY'
import fcntl, os, pathlib, sys
lock_p, pending_p, target = sys.argv[1:4]
with open(lock_p, "a+", encoding="utf-8") as lfh:
    os.chmod(lock_p, 0o600)
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        p = pathlib.Path(pending_p)
        lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        removed = False
        kept = []
        for ln in lines:
            if not removed and ln == target:
                removed = True
                continue
            if ln.strip():
                kept.append(ln)
        tmp_out = p.parent / f".{p.name}.atomic.tmp"
        tmp_out.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        os.chmod(tmp_out, 0o600)
        os.replace(tmp_out, p)
    finally:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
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
  ensure_python
  assert_zero_mac_broker_ports
  local probe_rc=0
  cmd_probe >/dev/null 2>&1 || probe_rc=$?
  if [ "${probe_rc}" -eq 78 ]; then
    cmd_probe >/dev/null
    exit 78
  fi
  if [ "${probe_rc}" -ne 0 ]; then
    die "Noesis is offline; refusing queue-flush"
  fi

  mkdir -p "${QUEUE_DIR}"
  chmod 700 "${QUEUE_DIR}"
  local lock_file="${QUEUE_DIR}/.queue.lock"
  local flush_lock_dir="${QUEUE_DIR}/.flush.lock.d"
  local corrupt_queue="${QUEUE_DIR}/corrupt_jobs.jsonl"

  # Acquire an exclusive single-flusher lock for the entire flush lifecycle so two concurrent
  # `queue-flush --confirm` calls can NEVER snapshot or dispatch duplicate jobs.
  if ! mkdir "${flush_lock_dir}" 2>/dev/null; then
    local holder_pid=""
    holder_pid="$(cat "${flush_lock_dir}/pid" 2>/dev/null || true)"
    if [ -n "${holder_pid}" ] && kill -0 "${holder_pid}" >/dev/null 2>&1; then
      die "another queue-flush is already running (pid=${holder_pid}); refusing duplicate dispatch"
    fi
    if [ -z "${holder_pid}" ]; then
      local lock_is_fresh="0"
      lock_is_fresh="$("${PYTHON_BIN}" - "${flush_lock_dir}" <<'PY'
import os, sys, time
try:
    age = time.time() - os.path.getmtime(sys.argv[1])
    print("1" if age < 30.0 else "0")
except OSError:
    print("0")
PY
)"
      if [ "${lock_is_fresh}" = "1" ]; then
        die "another queue-flush is already running (initializing); refusing duplicate dispatch"
      fi
    fi
    rm -rf "${flush_lock_dir}"
    mkdir "${flush_lock_dir}" 2>/dev/null || die "failed to acquire exclusive queue-flush lock"
  fi
  chmod 700 "${flush_lock_dir}"
  printf '%s\n' "$$" > "${flush_lock_dir}/pid.tmp"
  mv -f "${flush_lock_dir}/pid.tmp" "${flush_lock_dir}/pid"

  # Execute inside a subshell so EXIT trap cleanly releases flush_lock_dir & temp files on every path.
  (
    snap_file="$(mktemp "${QUEUE_DIR}/inflight.XXXXXX")"
    chmod 600 "${snap_file}"
    trap 'rm -rf "${flush_lock_dir}" "${snap_file}"' EXIT

    # Atomically snapshot current pending lines under LOCK_EX so concurrent queue-add never blocks or loses jobs.
    "${PYTHON_BIN}" - "${lock_file}" "${PENDING_QUEUE}" "${snap_file}" <<'PY'
import fcntl, os, pathlib, sys
lock_path, pending_p, snap_p = sys.argv[1:4]
with open(lock_path, "a+", encoding="utf-8") as lfh:
    os.chmod(lock_path, 0o600)
    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
    try:
        p = pathlib.Path(pending_p)
        lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        pathlib.Path(snap_p).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    finally:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
PY

    local line parsed_out jid kind base_ref ro cmd
    while IFS= read -r line <&3 || [ -n "${line}" ]; do
      [ -n "${line}" ] || continue
      set +e
      parsed_out="$("${PYTHON_BIN}" - "${line}" <<'PY'
import json, re, sys
try:
    obj = json.loads(sys.argv[1])
    if not isinstance(obj, dict):
        sys.exit(1)
    jid = str(obj["id"])
    kind = str(obj["kind"])
    base_ref = str(obj["base_ref"])
    ro = "1" if obj.get("readonly") else "0"
    cmd = str(obj["cmd"])
    if not jid or kind not in ("systemd", "tmux") or not base_ref or not cmd:
        sys.exit(1)
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$", jid):
        sys.exit(1)
    if ".." in base_ref or not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9._/@-]{0,127}$", base_ref):
        sys.exit(1)
    if any("\n" in v or "\r" in v for v in (jid, kind, base_ref, cmd)):
        sys.exit(1)
    print(jid)
    print(kind)
    print(base_ref)
    print(ro)
    print(cmd)
except Exception:
    sys.exit(1)
PY
)"
      parse_rc=$?
      set -e
      if [ "${parse_rc}" -ne 0 ]; then
        printf 'WARN: quarantining malformed queue line to %s\n' "${corrupt_queue}" >&2
        printf '%s\n' "${line}" >> "${corrupt_queue}"
        chmod 600 "${corrupt_queue}"
        remove_pending_line_atomic "${lock_file}" "${PENDING_QUEUE}" "${line}"
        continue
      fi

      {
        IFS= read -r jid
        IFS= read -r kind
        IFS= read -r base_ref
        IFS= read -r ro
        IFS= read -r cmd
      } <<EOF
${parsed_out}
EOF

      args=(--id "${jid}" --cmd "${cmd}" --base-ref "${base_ref}")
      if [ "${ro}" = "1" ]; then
        args+=(--readonly)
      fi

      # Isolate each per-job dispatch in a nested subshell and atomically remove each
      # dispatched line immediately so SIGKILL mid-batch never re-dispatches completed jobs.
      if [ "${kind}" = "tmux" ]; then
        if ( cmd_tmux_job "${args[@]}" </dev/null ); then
          printf '%s\n' "${line}" >> "${FLUSHED_QUEUE}"
          chmod 600 "${FLUSHED_QUEUE}"
          remove_pending_line_atomic "${lock_file}" "${PENDING_QUEUE}" "${line}"
        fi
      else
        if ( cmd_run_job "${args[@]}" </dev/null ); then
          printf '%s\n' "${line}" >> "${FLUSHED_QUEUE}"
          chmod 600 "${FLUSHED_QUEUE}"
          remove_pending_line_atomic "${lock_file}" "${PENDING_QUEUE}" "${line}"
        fi
      fi
    done 3< "${snap_file}"
  )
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

  ensure_python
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
    local val_out="" val_rc=0
    set +e
    val_out="$(agy plugin validate --strict --json "${dst}" 2>&1 </dev/null)"
    val_rc=$?
    set -e
    if [ "${val_rc}" -eq 0 ]; then
      printf '%s\n' "${val_out}"
    elif "${PYTHON_BIN}" -I - "${val_out}" <<'PY' >/dev/null 2>&1
import json, sys
raw = sys.argv[1]
start = raw.find("{")
end = raw.rfind("}")
if start == -1 or end == -1 or end < start:
    sys.exit(1)
doc = json.loads(raw[start : end + 1])
findings = doc.get("findings") if isinstance(doc, dict) else None
if not isinstance(findings, list) or not findings:
    sys.exit(1)
for item in findings:
    if not isinstance(item, dict):
        sys.exit(1)
    if (
        str(item.get("severity", "")).lower() != "warning"
        or str(item.get("file", "")) != "mcp_config.json"
        or "and a tool name can have at most 64" not in str(item.get("message", ""))
    ):
        sys.exit(1)
sys.exit(0)
PY
    then
      printf '%s\n' "${val_out}"
      printf 'WARN: noesis-remote-bridge has only agy 1.5.27+ MCP 64-char prefix-length warning(s) (0 errors)\n' >&2
    else
      printf '%s\n' "${val_out}" >&2
      return "${val_rc}"
    fi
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
