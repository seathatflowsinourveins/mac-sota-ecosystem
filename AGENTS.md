# Mac SOTA Ecosystem

Domain-neutral Apple Silicon foundation, plugins, evals, and ADRs. Extends [core/CHARTER.md](core/CHARTER.md) & [AGY guardrails](https://github.com/seathatflowsinourveins/agy-sota-convergence/blob/842e961fea7d2dcb97b1e608e450380eed174ff3/plugins/agy-sota-practice/rules/sota-harness-guardrails.md); plugin rules: `plugins/*/rules/AGENTS.md`.

1. **Upstream-First Autonomy:** Resolve in-scope work autonomously via evidence-based upstream choices ([ADRs](docs/adr/CATALOG.md)); no shims or unpinned installs.
2. **Delete-to-Add Zero Bloat:** One pinned upstream per job (`M0`-`M7`: [UPSTREAM_MAP.toml](UPSTREAM_MAP.toml), `mise.toml`, `uv.lock`). Retire obsolete overlap/bloat/refs when adding; seal via `scripts/sync_mac_manifest.py`.
3. **Clients & Unthrottled Local Evals:** Native signed-in clients ([ADR-0004](docs/adr/ADR-0004.md); normal speed, no OAuth proxies; Bifrost held, direct `Ollama`/`mlx-lm`); official SDKs + `fnox` (no `.env*`). Keep SIM/PAPER-equivalent local evals unthrottled and domain-neutral ([ADR-0002](docs/adr/ADR-0002.md)).
4. **Non-Bureaucratic Security Hygiene:** Fail-closed defaults: `127.0.0.1` loopback (no Funnel/AirPlay `5000`/`7000`), `MAC_BROKER_PORTS=0`, zero raw secrets, project MCPs out of Layer A/B ([ADR-0001](docs/adr/ADR-0001.md)), `/bin/bash` 3.2.
5. **Anti-False-Green Checks ([justfile](justfile)):** `uv sync --locked --group dev`, `just check`, `just security`, `just doctor`, `just plugins-validate`. Report verbatim counts/exit codes/blockers; never grade skips or partial runs green.
