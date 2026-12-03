#!/usr/bin/env bash
# Fail-closed remote XERJ stdio MCP launcher for the off-repo noesis-remote-bridge Mac plugin.
# Connects strictly to Noesis over Tailscale HTTPS (or an explicit loopback SSH tunnel), never
# starts or modifies the Mac's local XERJ daemon, and degrades fast (<=1.5s) when Noesis sleeps.
# Compatible with macOS Bash 3.2+ and Linux Bash.
set -euo pipefail

NOESIS_TAILSCALE_HOST="${NOESIS_TAILSCALE_HOST:-noesis.example.ts.net}"
NOESIS_XERJ_PORT="${NOESIS_XERJ_PORT:-9200}"
NOESIS_XERJ_URL="${NOESIS_XERJ_URL:-https://${NOESIS_TAILSCALE_HOST}:${NOESIS_XERJ_PORT}}"
NOESIS_ALLOWED_TAILNET_SUFFIX="${NOESIS_ALLOWED_TAILNET_SUFFIX:-.ts.net}"
NOESIS_PROBE_TIMEOUT_SECS="${NOESIS_PROBE_TIMEOUT_SECS:-1.5}"
OFFLINE_CACHE_DIR="${NOESIS_OFFLINE_MIRROR_DIR:-${HOME}/.cache/noesis-offline-mirror}"

# Resolve usable Python 3 (avoids untrusted mise shims) for strict RFC-3986 URL host validation.
PYTHON_BIN=""
for py_cand in /usr/bin/python3 /opt/homebrew/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
  if [ -n "${py_cand}" ] && [ -x "${py_cand}" ] && "${py_cand}" -c 'import urllib.parse' >/dev/null 2>&1 </dev/null; then
    PYTHON_BIN="${py_cand}"
    break
  fi
done

if [ -z "${PYTHON_BIN}" ]; then
  printf '{"status":"refused","reason":"missing_python_url_validator"}\n' >&2
  exit 78
fi

# Fail-closed URL policy: parse scheme, hostname, and reject userinfo/control chars/example placeholders.
# Permit ONLY Tailscale MagicDNS (*<NOESIS_ALLOWED_TAILNET_SUFFIX> over HTTPS, excluding *.example.ts.net)
# or explicit SSH-forwarded loopback tunnels (127.0.0.1 / localhost over HTTP, strictly excluding Mac's
# own local XERJ daemon port 9200 and forbidden broker/CDP ports).
# Emits properly JSON-escaped stderr with userinfo, query, and fragment stripped (never leaks credentials).
SANITIZED_XERJ_URL=""
if ! SANITIZED_XERJ_URL="$("${PYTHON_BIN}" - "${NOESIS_XERJ_URL}" "${NOESIS_ALLOWED_TAILNET_SUFFIX}" "${NOESIS_PROBE_TIMEOUT_SECS}" <<'PY'
import json, math, sys
from urllib.parse import urlsplit, urlunsplit

url = sys.argv[1]
suffix = sys.argv[2].strip().lower()
timeout_raw = sys.argv[3]
forbidden_loopback_ports = {
    # Broker / CDP & AirPlay ports
    4001, 4002, 5000, 7000, 7496, 7497, 8796, 8798, 9223,
    # Creative studio loopback ports (ADR-0006)
    9981, 9870, 9876, 13316, 9877, 57120, 57110,
    # Local Mac / Noesis web portal & LLM loopback ports (prevent misdirection)
    1420, 2718, 2918, 4213, 5250, 6900, 7775, 8000, 8080, 8181, 8210, 8280, 11434, 20128,
}

def redact_url(raw: str) -> str:
    try:
        p = urlsplit(raw)
        netloc = p.netloc
        if "@" in netloc:
            _, hostpart = netloc.rsplit("@", 1)
            netloc = f"***@{hostpart}"
        return urlunsplit((p.scheme, netloc, p.path, "", ""))
    except Exception:
        return "<unparseable-url>"

def refuse(reason: str = "non_tailnet_or_non_loopback_url") -> None:
    print(
        json.dumps(
            {
                "status": "refused",
                "reason": reason,
                "url": redact_url(url),
            }
        ),
        file=sys.stderr,
    )
    sys.exit(1)

try:
    timeout_val = float(timeout_raw)
    if not math.isfinite(timeout_val) or timeout_val <= 0.0 or timeout_val > 1.5:
        refuse("invalid_probe_timeout_secs")
except ValueError:
    refuse("invalid_probe_timeout_secs")

if not suffix.startswith(".") or not suffix.endswith(".ts.net"):
    refuse()
if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
    refuse()
try:
    parts = urlsplit(url)
    port = parts.port
except ValueError:
    refuse()
if parts.username is not None or parts.password is not None:
    refuse()
host = (parts.hostname or "").lower()
scheme = (parts.scheme or "").lower()
if not host:
    refuse()
if scheme == "https" and host.endswith(suffix) and len(host) > len(suffix):
    if host == "noesis.example.ts.net" or host.endswith(".example.ts.net"):
        refuse()
    print(redact_url(url))
    sys.exit(0)
if scheme == "http" and host in ("127.0.0.1", "localhost"):
    if port == 9200:
        refuse("refused_local_mac_xerj_loopback_port")
    if port in forbidden_loopback_ports:
        refuse("refused_forbidden_loopback_port")
    print(redact_url(url))
    sys.exit(0)
refuse()
PY
)"; then
  exit 78
fi

# Resolve official upstream xerj binary cleanly across macOS ARM64 & Linux user-space installs.
XERJ_BIN=""
for candidate in \
  "${HOME}/.local/bin/xerj" \
  "${HOME}/.local/share/mise/shims/xerj" \
  "/opt/homebrew/bin/xerj" \
  "$(command -v xerj 2>/dev/null || true)"; do
  if [ -n "${candidate}" ] && [ -x "${candidate}" ]; then
    XERJ_BIN="${candidate}"
    break
  fi
done

if [ -z "${XERJ_BIN}" ]; then
  printf '{"status":"missing_binary","binary":"xerj","hint":"Install official xerj binary into ~/.local/bin/xerj"}\n' >&2
  exit 127
fi

# Fast <=1.5s reachability probe so offline/sleeping Noesis never hangs Mac MCP initialization.
# Authenticated XERJ servers respond HTTP 401/403 to unauthenticated GET / — treat 200/204/401/403 as reachable!
PROBE_URL="${SANITIZED_XERJ_URL%/}/"
HTTP_CODE="$(curl -sS --noproxy '*' --connect-timeout 1 --max-time "${NOESIS_PROBE_TIMEOUT_SECS}" -o /dev/null -w '%{http_code}' "${PROBE_URL}" 2>/dev/null || echo "000")"
case "${HTTP_CODE}" in
  200|204|401|403)
    ;;
  *)
    "${PYTHON_BIN}" - "${HTTP_CODE}" "${SANITIZED_XERJ_URL}" "${NOESIS_PROBE_TIMEOUT_SECS}" "${OFFLINE_CACHE_DIR}" <<'PY' >&2
import json, sys
print(
    json.dumps(
        {
            "status": "noesis_offline",
            "http_code": sys.argv[1],
            "url": sys.argv[2],
            "timeout_secs": sys.argv[3],
            "action": "exited_75_use_local_mac_xerj_and_offline_cache",
            "recommended_fallback": "local_mac_xerj_and_offline_manifest_cache",
            "cache_dir": sys.argv[4],
        }
    )
)
PY
    exit 75
    ;;
esac

# Never auto-start or disturb local Mac XERJ; strictly proxy to verified remote Noesis XERJ.
# Support both NOESIS_XERJ_API_KEY and fnox profile's NOESIS_XERJ_AUTH (stripping optional "ApiKey " prefix).
export XERJ_NO_AUTOSTART=1
export XERJ_DISABLE_FEEDBACK=true
export XERJ_URL="${SANITIZED_XERJ_URL}"
raw_xerj_key="${NOESIS_XERJ_API_KEY:-${NOESIS_XERJ_AUTH:-}}"
if [ -n "${raw_xerj_key}" ]; then
  raw_xerj_key="${raw_xerj_key#ApiKey }"
  export XERJ_API_KEY="${raw_xerj_key}"
fi

exec "${XERJ_BIN}" mcp \
  --url "${SANITIZED_XERJ_URL}" \
  --no-autostart \
  --disable-feedback
