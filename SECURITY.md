# Security Policy

This repository enforces the **TIER-0 RULE — SOTA Upstream Convergence Always** (verified OSI upstream SOTA libraries, frameworks, data feeds, and workflows first; zero custom shims, zero ad-hoc reinvention, zero fake-green shortcuts, and strict Delete-to-Add) alongside a **domain-neutral, fail-closed, zero-secret** Layer-A security posture across all scripts, LaunchAgent templates, off-repo plugins, workflows, and architectural records (see [`docs/adr/ADR-0001.md`](docs/adr/ADR-0001.md), [`docs/adr/ADR-0002.md`](docs/adr/ADR-0002.md), and [`docs/adr/ADR-0008.md`](docs/adr/ADR-0008.md)).

## Baseline Layer-A Security Invariants

1. **Zero Broker Ports & AirPlay Port Refusal (`MAC_BROKER_PORTS=0`):** Local foundation, research, creative, and federation surfaces MUST keep forbidden broker/CDP ports (`4001`, `4002`, `7496`, `7497`, `8796`, `8798`, `9223`) closed and refuse macOS AirPlay ports (`5000`, `7000`). Enforced statically via `rules/zero_self_invention.yml`, `scripts/sync_mac_manifest.py`, and `scripts/verify_clean_install_layers.sh`, and verified live read-only via `scripts/doctor-mac-foundation.sh`.
2. **Loopback & Private Tailscale Binds Only:** All local foundation, research, and creative services bind strictly to `127.0.0.1` with zero `0.0.0.0` wildcard listeners. Opt-in dual-machine federation uses private Tailscale WireGuard (`--refuse-public`, `ForwardAgent no`, zero Tailscale Funnel) and fails closed (exit `78`) on invalid hosts, ports, or unsafe flags.
3. **Zero Raw Secrets & Immutable Host Perimeters:** Never commit, read, print, or embed raw credentials, `.env*` files, `age.txt`, `auth.json`, `mcp_oauth_tokens.json`, `config.json`, or private SSH/TLS keys. Programmatic secrets are injected solely through encrypted `fnox` + `age` profiles, and `scripts/doctor-mac-foundation.sh` operates strictly read-only without reading admin keys or token stores.
4. **Domain-Neutral Global Scope & Bash 3.2 Fail-Closed Discipline:** Keep project-specific MCPs, TradingView/broker bleed, and isolated studio/vault concerns strictly out of Layer-A/B global configs, maintain stock macOS `/bin/bash` 3.2 compatibility across shell scripts, preserve `Never restart` on live interactive sessions, and reject retired shims/plists fail-closed.
5. **Fail-Closed CI, CodeQL & Supply-Chain Controls:** GitHub Actions workflows enforce top-level `permissions: {}`, least-privilege `contents: read`, `persist-credentials: false`, full 40-character commit SHA action pins, and dual-OS verification (`ubuntu-latest` + Apple Silicon `macos-15`) covering **CodeQL** default setup, **Gitleaks** (`.gitleaks.toml`), **Socket Security**, **Trivy** (vulnerabilities, secrets, misconfigurations, and SPDX license firewall), **Zizmor** (`--offline --strict-collection --persona=pedantic`), **OSV-Scanner**, **Syft** CycloneDX SBOM, `ast-grep`, `shellcheck`, `actionlint`, and a strict **7-day release cooldown** on project lockfiles (`[tool.uv] exclude-newer = "7 days"`, Dependabot 7-day cooldown).

## Verifying Security Gates Locally

Run the full fail-closed verification and security suites from the repository root:

```bash
just check
just security
just doctor
```

## Reporting a Vulnerability

**GitHub Private Vulnerability Reporting** is enabled for this repository. If you discover a security issue, secret-handling gap, loopback/port invariant bypass, plugin launcher flaw, or CI supply-chain weakness, report it privately via [GitHub Private Vulnerability Reporting](https://github.com/seathatflowsinourveins/mac-sota-ecosystem/security/advisories/new).

Please do **not** open public issues for undisclosed vulnerabilities and do **not** include raw credentials, tokens, private tailnet identifiers, or sensitive host data in any report or reproduction case.
