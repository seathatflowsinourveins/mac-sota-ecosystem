# Mac SOTA Ecosystem

Domain-neutral Apple Silicon foundation, off-repo plugins, evals, and ADRs. Extends [core/CHARTER.md](core/CHARTER.md) and [AGY guardrails](https://github.com/seathatflowsinourveins/agy-sota-convergence/blob/8cba0396a074b9684f10dcf4bb777a1a4bf09846/plugins/agy-sota-practice/rules/sota-harness-guardrails.md); plugin rules: `plugins/*/rules/AGENTS.md`.

1. **Upstream-First:** Make evidence-based upstream-first autonomous in-scope decisions ([ADRs](docs/adr/CATALOG.md)); no shims or unpinned installs.
2. **One Tool Per Job:** Keep one pinned upstream per job (`M0`–`M7`: [UPSTREAM_MAP.toml](UPSTREAM_MAP.toml), `mise.toml`, `uv.lock`). Add/replace only for a real consumer, retiring overlap and its refs together; sync tracked edits via `scripts/sync_mac_manifest.py`.
3. **Clients & APIs:** Use native signed-in interactive clients and agent workflows ([ADR-0004](docs/adr/ADR-0004.md); normal speed, no OAuth proxies; Bifrost held, direct `Ollama`/`mlx-lm`). Use official provider SDKs and approved banked credentials (`fnox`, never `.env*`) only for named framework/API consumers.
4. **Isolation:** Loopback `127.0.0.1` only (no Funnel/AirPlay `5000`/`7000`), `MAC_BROKER_PORTS=0` (no broker/CDP ports or raw secrets), project MCPs out of Layer A/B ([ADR-0001](docs/adr/ADR-0001.md)), `/bin/bash` 3.2 scripts.
5. **Checks ([justfile](justfile)):** `uv sync --locked --group dev`; `just check` (functional `pytest`, `ruff`, `ty`, `ast-grep`, manifest/pin/docs, `shellcheck`, `actionlint`, redacted `gitleaks`), `just security`, `just doctor`, `just plugins-validate`.
