# Sovereign Mac SOTA Ecosystem — Task Runner (casey/just)
set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

# Install Layer-A general foundation + agy-sota-practice + general-research-rag
bootstrap:
    bash scripts/install-mac-foundation.sh

# Zero-touch full Mac setup: Layer-A + research uv group + launchd + creative + Noesis bridge
bootstrap-full:
    bash scripts/install-mac-foundation.sh --with-research --with-launchd --with-creative --with-noesis-bridge

# Read-only workstation hygiene, MAC_BROKER_PORTS=0, charter, XERJ, and plugin doctor
doctor:
    bash scripts/doctor-mac-foundation.sh

# Full local verification suite (fmt, lint, typecheck, ast-grep, manifest, layers, docs, shellcheck, actionlint, pytest, gitleaks)
check:
    uv run --no-sync ruff format --check tests scripts evals
    uv run --no-sync ruff check tests scripts evals
    uv run --no-sync ty check tests scripts evals
    ast-grep scan --config sgconfig.yml
    uv run --no-sync python scripts/sync_mac_manifest.py --check
    uv run --no-sync python scripts/check_upstream_drift.py --check-parity
    bash scripts/verify_clean_install_layers.sh
    uv run --no-sync zensical build --clean --strict
    bash -c 'scripts=(); while IFS= read -r -d "" s; do scripts+=("$s"); done < <(find scripts plugins -type f -name "*.sh" -print0 | sort -z); [ "${#scripts[@]}" -gt 0 ]; for s in "${scripts[@]}"; do bash -n "$s"; done; shellcheck "${scripts[@]}"'
    actionlint
    uv run --no-sync pytest -q
    gitleaks dir --redact --config .gitleaks.toml --no-banner .

# Security & supply-chain suite (gitleaks, zizmor pedantic, actionlint, trivy vuln/secret/misconfig + SPDX license firewall)
security:
    gitleaks dir --redact --config .gitleaks.toml --no-banner .
    zizmor --offline --strict-collection --persona=pedantic .
    actionlint
    trivy fs --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --skip-dirs .venv,.git,site,.cache,.ruff_cache,.pytest_cache,.hypothesis .
    trivy fs --scanners license --severity HIGH,CRITICAL --exit-code 1 --skip-dirs .venv,.git,site,.cache,.ruff_cache,.pytest_cache,.hypothesis --config .github/trivy-license-fs.yaml .

# Start / stop / inspect Mac-native AirPlay-safe research portals (offset +200)
research-up:
    bash scripts/research_portals.sh up

research-down:
    bash scripts/research_portals.sh down

research-status:
    bash scripts/research_portals.sh status

# Run standalone Mac-native multi-runtime convergence loop on current or target repo
converge target=".":
    bash scripts/run_mac_convergence_loop.sh --once --target-repo "{{target}}"

# Run Inspect AI domain-neutral Mac harness evaluation suite
eval *args="":
    uv run --group research inspect eval evals/mac_harness_eval.py {{args}}

# Install & verify loopback-only native LaunchAgents (preserves upstream org.xerj.node; org.xerj.local fallback + org.bifrost.local)
launchd-install:
    bash scripts/install-mac-foundation.sh --with-launchd --skip-runtimes --skip-uv-sync --skip-doctor

launchd-status:
    bash -c 'if command -v launchctl >/dev/null 2>&1; then for lbl in org.xerj.node org.xerj.local org.bifrost.local local.knowledge.ollama; do launchctl print "gui/$(id -u)/${lbl}" >/dev/null 2>&1 && echo "[LOADED] ${lbl}" || echo "[NOT LOADED] ${lbl}"; done; else echo "launchctl unavailable (non-macOS host)"; fi'

# Validate all 4 off-repo AGY plugins in strict JSON mode (fails immediately on any error or finding)
plugins-validate:
    bash -euo pipefail -c 'for p in plugins/*; do [[ -d "$p" ]] || continue; out="$(agy plugin validate --strict --json "$p")"; printf "%s\n" "$out"; uv run --no-sync python -c "import json,sys; d=json.loads(sys.argv[1]); sys.exit(0 if d.get(\"findings\") == [] else 1)" "$out"; done'

# Probe active multi-model router + Noesis Tailscale reachability
noesis-probe:
    bash scripts/model_router_probe.sh
    bash scripts/noesis_dispatch.sh probe

# Manage local SSH tunnel for Noesis web portals (defaults to start; pass stop or status)
noesis-tunnel action="start":
    bash scripts/noesis_dispatch.sh portal-tunnel "{{action}}"

# Preview the pinned Mac Orca bidirectional remote serve LaunchAgent plan
orca-remote-plan:
    bash scripts/orca_mac_remote_serve.sh plan --dry-run

# Check offline upstream parity and query live GitHub/PyPI/npm drift
upstream-drift:
    uv run --no-sync python scripts/check_upstream_drift.py --check-parity --online --lifecycle-gate negative
