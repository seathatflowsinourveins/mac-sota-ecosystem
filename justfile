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
    #!/usr/bin/env bash
    set -euo pipefail
    exec uv run --no-sync python -I - <<'PY'
    import json
    import re
    import subprocess
    import sys
    from pathlib import Path

    def reject(reason):
        raise ValueError(reason)

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            reject("duplicate JSON member")
        return dict(pairs)

    def decode(raw):
        result = json.loads(raw, object_pairs_hook=unique, parse_constant=reject)
        if not isinstance(result, dict):
            reject("expected JSON object")
        return result

    def prefix_warning(item, name):
        if not isinstance(item, dict) or item.get("severity") != "warning":
            return False
        message = item.get("message")
        if item.get("file") != "mcp_config.json" or not isinstance(message, str):
            return False
        match = re.fullmatch(
            r'''server "([\w.-]+)": tools with names longer than (\d+) characters won't load: '''
            r'their names start with "([^"]+)" \((\d+) characters\), '
            r'and a tool name can have at most 64\. Shorten the plugin or server name\.?',
            message,
        )
        if not match:
            return False
        server, room, prefix, length = match.groups()
        return (prefix == f"mcp_{name}_{server}_" and length == str(len(prefix))
                and room == str(64 - len(prefix)))

    root = Path("plugins")
    expected = ["creative-av-sota-mcp", "general-research-rag",
                "noesis-remote-bridge", "touchdesigner-sota-mcp"]
    if root.is_symlink() or not root.is_dir():
        sys.exit("plugins must be a local directory")
    actual = sorted(p.name for p in root.iterdir() if p.is_dir() or p.is_symlink())
    if actual != expected:
        sys.exit(f"plugins mismatch: expected {expected}, found {actual}")
    for name in expected:
        path = root / name
        manifest = path / "plugin.json"
        try:
            if path.is_symlink() or manifest.is_symlink() or not manifest.is_file():
                reject("expected local plugin.json")
            if decode(manifest.read_text())["name"] != name:
                reject("manifest identity mismatch")
            proc = subprocess.run(["agy", "plugin", "validate", "--strict", "--json", str(path)],
                                  capture_output=True, stdin=subprocess.DEVNULL)
            result = decode(proc.stdout.decode())
            if result["name"] != name or not isinstance(result["findings"], list):
                reject("invalid plugin identity or findings")
            for key, target in (("dir", path), ("manifest", manifest)):
                if key not in result:
                    continue
                if not isinstance(result[key], str) or not result[key]:
                    reject(f"invalid {key}")
                reported = Path(result[key])
                # agy reports plugin.json relative to the validated directory.
                # Also accept the exact repo-relative or absolute identity.
                if key == "manifest" and not reported.is_absolute() and reported.parts[:1] != root.parts:
                    reported = path / reported
                if reported.resolve(strict=True) != target.resolve(strict=True):
                    reject(f"{key} mismatch")
            if (any(result.get(key, True) is not True for key in ("ok", "valid"))
                    or result.get("errors", []) != [] or "status" in result):
                reject("contradictory or unsupported result")
            findings = result["findings"]
            count = len(findings)
            diagnostic = f"Error: validation failed in strict mode: {count} warning"
            diagnostic += "" if count == 1 else "s"
            if (proc.returncode == 1 and count and all(prefix_warning(i, name) for i in findings)
                    and proc.stderr.decode() in (diagnostic, diagnostic + "\n", diagnostic + "\r\n")):
                print(f"WARN: {path} has {count} MCP 64-char prefix-length warning(s)", file=sys.stderr)
            elif proc.returncode or findings or proc.stderr:
                reject(f"unexpected strict validation result (exit {proc.returncode})")
            print(json.dumps(result))
        except (OSError, KeyError, ValueError, RuntimeError) as exc:
            sys.exit(f"{path}: {exc}")
    PY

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

# Check structured LaunchAgent bindings and OPA Rego v1 policy
policy-check:
    uv run --no-sync pytest -q tests/test_mac_foundation.py -k "launchd_bind_arguments or launchd_plist_valid_xml_and_loopback_only"
    opa test --fail-on-empty policy -v
