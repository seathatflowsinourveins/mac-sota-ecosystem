#!/usr/bin/env bash
# Fail-closed remote XERJ stdio MCP launcher for the off-repo noesis-remote-bridge Mac plugin.
# Connects strictly to Noesis over Tailscale HTTPS (or an explicit loopback SSH tunnel), never
# starts or modifies the Mac's local XERJ daemon, and degrades fast (<=1.5s) when Noesis sleeps.
# Compatible with macOS Bash 3.2+ and Linux Bash.
set -euo pipefail

NOESIS_TAILSCALE_HOST="${NOESIS_TAILSCALE_HOST:-noesis.example.ts.net}"
NOESIS_XERJ_PORT="${NOESIS_XERJ_PORT:-9200}"
NOESIS_XERJ_URL="${NOESIS_XERJ_URL:-https://${NOESIS_TAILSCALE_HOST}:${NOESIS_XERJ_PORT}}"
NOESIS_PROBE_TIMEOUT_SECS="${NOESIS_PROBE_TIMEOUT_SECS:-1.5}"
OFFLINE_CACHE_DIR="${NOESIS_OFFLINE_MIRROR_DIR:-${HOME}/.cache/noesis-offline-mirror}"

# Fail-closed URL policy: permit ONLY Tailscale MagicDNS (*.ts.net over HTTPS)
# or an explicit local SSH tunnel on loopback (127.0.0.1 / localhost).
case "${NOESIS_XERJ_URL}" in
  https://*.ts.net:*|https://*.ts.net|https://*.ts.net/*)
    ;;
  http://127.0.0.1:*|http://localhost:*)
    ;;
  *)
    printf '{"status":"refused","reason":"non_tailnet_or_non_loopback_url","url":"%s"}\n' "${NOESIS_XERJ_URL}" >&2
    exit 78
    ;;
esac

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
PROBE_URL="${NOESIS_XERJ_URL%/}/"
if ! curl -fsS --connect-timeout 1 --max-time "${NOESIS_PROBE_TIMEOUT_SECS}" -o /dev/null "${PROBE_URL}" 2>/dev/null; then
  printf '{"status":"noesis_offline","url":"%s","timeout_secs":"%s","fallback":"local_mac_xerj_and_offline_manifest_cache","cache_dir":"%s"}\n' \
    "${NOESIS_XERJ_URL}" "${NOESIS_PROBE_TIMEOUT_SECS}" "${OFFLINE_CACHE_DIR}" >&2
  exit 75
fi

# Never auto-start or disturb local Mac XERJ; strictly proxy to verified remote Noesis XERJ.
export XERJ_NO_AUTOSTART=1
export XERJ_DISABLE_FEEDBACK=true
export XERJ_URL="${NOESIS_XERJ_URL}"

exec "${XERJ_BIN}" mcp \
  --url "${NOESIS_XERJ_URL}" \
  --no-autostart \
  --disable-feedback
