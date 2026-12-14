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

# Validate all 4 off-repo AGY plugins in strict JSON mode (fails closed on any error, unexpected stderr, malformed JSON, or non-prefix finding; warns on agy 1.5.27+ MCP 64-char prefix-length advisories)
plugins-validate:
    bash -euo pipefail -c 'errf="$(mktemp)"; trap "rm -f \"\${errf:-}\"" EXIT; count=0; for p in plugins/*; do [[ -d "$p" ]] || continue; count=$((count + 1)); rc=0; out="$(agy plugin validate --strict --json "$p" 2>"$errf")" || rc=$?; printf "%s\n" "$out"; if ! uv run --no-sync python -W error -c "import json,pathlib,re,sys; p,rc,raw,ef=sys.argv[1],int(sys.argv[2]),sys.argv[3],sys.argv[4]; err=pathlib.Path(ef).read_text(encoding=\"utf-8\",errors=\"replace\"); nd=lambda pairs:(_ for _ in ()).throw(ValueError(\"dup\")) if len({k for k,_ in pairs})!=len(pairs) else dict(pairs); bc=lambda c:(_ for _ in ()).throw(ValueError(c)); d=json.loads(raw,object_pairs_hook=nd,parse_constant=bc) if raw.strip() else None; f=d.get(\"findings\") if isinstance(d,dict) else None; pat=re.compile(r\"server \x22[^\x22]+\x22: tools with names longer than [0-9]+ characters won\x27t load: their names start with \x22mcp_[^\x22]+\x22 \([0-9]+ characters\), and a tool name can have at most 64\. Shorten the plugin or server name\.?\"); ok_clean=(rc==0 and f==[] and err==\"\"); ok_items=(isinstance(f,list) and bool(f) and all(isinstance(i,dict) and isinstance(i.get(\"severity\"),str) and i[\"severity\"].lower()==\"warning\" and i.get(\"file\")==\"mcp_config.json\" and isinstance(i.get(\"message\"),str) and bool(pat.fullmatch(i[\"message\"])) for i in f)); exp_err=(\"Error: validation failed in strict mode: \"+str(len(f))+(\" warning\" if len(f)==1 else \" warnings\")) if isinstance(f,list) else \"\"; ok_prefix=(ok_items and ((rc==0 and err==\"\") or (rc==1 and err in (exp_err,exp_err+\"\n\",exp_err+\"\r\n\")))); print(f\"WARN: {p} has {len(f)} agy 1.5.27+ MCP 64-char prefix-length warning(s) (0 errors)\",file=sys.stderr) if ok_prefix else None; sys.exit(0 if (ok_clean or ok_prefix) else 1)" "$p" "$rc" "$out" "$errf"; then cat "$errf" >&2; exit 1; fi; done; [[ "$count" -eq 4 ]]'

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
