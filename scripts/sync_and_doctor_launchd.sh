#!/usr/bin/env bash
# On-demand / Orca-scheduled macOS self-healing sync & doctor runner (zero custom cron LaunchAgent).
# 1. Runs `git pull --ff-only` ONLY if working tree is clean (never clobbers local edits).
# 2. Runs doctor-mac-foundation.sh --json.
# 3. Mirrors read-only Noesis manifests if Noesis is reachable within <=1.5s.
# 4. Writes structured JSON status receipt to ~/.local/state/mac-sota/last_sync_doctor.json.
# Exit status: 1 when doctor fails, otherwise 3 when an attempted mirror failed, otherwise 0.
# By default an unreachable Noesis is optional: it is not attempted and reports
# noesis_offline_skipped. With --require-mirror every run invokes the writer, so the effective
# receipt (including offline) is recorded, and anything short of a verified publication exits 3.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="${MAC_SOTA_REPO_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
STATE_DIR="${MAC_SOTA_STATE_DIR:-${HOME}/.local/state/mac-sota}"
RECEIPT_FILE="${STATE_DIR}/last_sync_doctor.json"

DRY_RUN=false
REQUIRE_MIRROR=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=true ;;
    --require-mirror) REQUIRE_MIRROR=true ;;
    -h|--help)
      printf 'Usage: sync_and_doctor_launchd.sh [--dry-run] [--require-mirror]\n'
      exit 0
      ;;
    *)
      printf 'ERROR: unknown option: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

export PATH="${PATH}:${HOME}/.local/share/mise/shims:${HOME}/.local/bin:/opt/homebrew/bin:/usr/sbin:/sbin"

PYTHON_BIN=""
for _py in "${REPO_DIR}/.venv/bin/python3" "$(command -v python3 2>/dev/null || true)" "/usr/bin/python3"; do
  if [[ -n "${_py}" && -x "${_py}" ]] && "${_py}" -c '' >/dev/null 2>&1; then
    PYTHON_BIN="${_py}"
    break
  fi
done
[[ -n "${PYTHON_BIN}" ]] || { printf 'ERROR: usable python3 not found\n' >&2; exit 1; }

git_sync_status="skipped_not_git_repo"
if [[ -e "${REPO_DIR}/.git" ]] && git -C "${REPO_DIR}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git_status_rc=0
  git_status_out=""
  git_status_out="$(git -C "${REPO_DIR}" status --porcelain 2>/dev/null)" || git_status_rc=$?
  if [[ "${git_status_rc}" -ne 0 ]]; then
    git_sync_status="skipped_git_status_failed"
  elif [[ -n "${git_status_out}" ]]; then
    git_sync_status="skipped_dirty_tree"
  elif [[ "${DRY_RUN}" == true ]]; then
    git_sync_status="dry_run_clean_tree"
  else
    if git -C "${REPO_DIR}" pull --ff-only --quiet >/dev/null 2>&1; then
      git_sync_status="updated_ff_only"
    else
      git_sync_status="skipped_offline_or_diverged"
    fi
  fi
fi

doctor_verdict="dry_run"
doctor_rc=0
if [[ "${DRY_RUN}" != true ]]; then
  if [[ -x "${SCRIPT_DIR}/doctor-mac-foundation.sh" ]]; then
    doctor_out="$("${SCRIPT_DIR}/doctor-mac-foundation.sh" --json 2>/dev/null || true)"
    if printf '%s' "${doctor_out}" | grep -q '"passed": true'; then
      doctor_verdict="PASS"
      doctor_rc=0
    else
      doctor_verdict="FAIL"
      doctor_rc=1
    fi
  else
    doctor_verdict="FAIL_MISSING_DOCTOR"
    doctor_rc=1
  fi
fi

noesis_mirror_status="skipped_unavailable"
if [[ -x "${SCRIPT_DIR}/noesis_dispatch.sh" ]]; then
  if [[ "${DRY_RUN}" == true ]]; then
    noesis_mirror_status="dry_run_ready"
  elif "${SCRIPT_DIR}/noesis_dispatch.sh" probe >/dev/null 2>&1; then
    if "${SCRIPT_DIR}/noesis_dispatch.sh" sync-mirror >/dev/null 2>&1; then
      noesis_mirror_status="mirrored_ok"
    else
      noesis_mirror_status="mirror_failed"
    fi
  elif [[ "${REQUIRE_MIRROR}" == true ]]; then
    # The writer records the effective offline receipt; a required caller must see the failure.
    if "${SCRIPT_DIR}/noesis_dispatch.sh" sync-mirror >/dev/null 2>&1; then
      noesis_mirror_status="mirrored_ok"
    else
      noesis_mirror_status="mirror_failed"
    fi
  else
    noesis_mirror_status="noesis_offline_skipped"
  fi
elif [[ "${REQUIRE_MIRROR}" == true && "${DRY_RUN}" != true ]]; then
  noesis_mirror_status="mirror_failed"
fi

router_route="dry_run"
if [[ -x "${SCRIPT_DIR}/model_router_probe.sh" ]]; then
  if [[ "${DRY_RUN}" == true ]]; then
    router_route="dry_run"
  else
    router_route="$("${SCRIPT_DIR}/model_router_probe.sh" | "${PYTHON_BIN}" -c 'import json,sys; print(json.load(sys.stdin).get("active_route","unknown"))' 2>/dev/null || echo "unknown")"
  fi
fi

receipt_json="$("${PYTHON_BIN}" - \
  "${REPO_DIR}" \
  "${git_sync_status}" \
  "${doctor_verdict}" \
  "${noesis_mirror_status}" \
  "${router_route}" \
  "${DRY_RUN}" <<'PY'
import datetime, json, sys
repo_dir, git_sync, doc_verdict, mirror_st, router_route, dry_run = sys.argv[1:7]
print(json.dumps({
    "schema_version": "mac-sota.sync-doctor-receipt.v1",
    "ran_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "dry_run": dry_run == "true",
    "repo_dir": repo_dir,
    "git_sync_status": git_sync,
    "doctor_verdict": doc_verdict,
    "noesis_mirror_status": mirror_st,
    "active_model_route": router_route,
}, indent=2))
PY
)"

if [[ "${DRY_RUN}" == true ]]; then
  printf '%s\n' "${receipt_json}"
  exit 0
fi

mkdir -p "${STATE_DIR}"
printf '%s\n' "${receipt_json}" > "${RECEIPT_FILE}"
printf '%s\n' "${receipt_json}"
if [[ "${doctor_rc}" -ne 0 ]]; then
  exit "${doctor_rc}"
fi
if [[ "${noesis_mirror_status}" == "mirror_failed" ]]; then
  exit 3
fi
exit 0
