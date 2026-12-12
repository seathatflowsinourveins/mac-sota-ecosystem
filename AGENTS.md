# Mac SOTA Ecosystem

Apple Silicon foundation, plugins, evals & ADRs. Extends [core/CHARTER.md](core/CHARTER.md) & [AGY guardrails](https://github.com/seathatflowsinourveins/agy-sota-convergence/blob/d367e1cab8f90563957e62be1bf633452fe106b0/plugins/agy-sota-practice/rules/sota-harness-guardrails.md); plugin rules: `plugins/*/rules/AGENTS.md`.

1. **Upstream-First:** Verified upstream choices ([ADRs](docs/adr/CATALOG.md)); no shims or unpinned installs.
2. **Delete-to-Add:** One pin per job (`M0`-`M7`: [UPSTREAM_MAP.toml](UPSTREAM_MAP.toml), `mise.toml`, `uv.lock`); retire overlap & seal (`scripts/sync_mac_manifest.py`).
3. **Clients & Evals:** Native clients ([ADR-0004](docs/adr/ADR-0004.md); normal speed, no OAuth proxies; Bifrost held, direct `Ollama`/`mlx-lm`), official SDKs + `fnox` (no `.env*`), unthrottled domain-neutral SIM/PAPER evals ([ADR-0002](docs/adr/ADR-0002.md)).
4. **Scoped `xerj` & Security:** `127.0.0.1` loopback (no Funnel/AirPlay `5000`/`7000`), `MAC_BROKER_PORTS=0`, zero secrets, project MCPs out of Layer A/B ([ADR-0001](docs/adr/ADR-0001.md)), `/bin/bash` 3.2. Scope `xerj` to `v1-mac-sota-ecosystem`/`v1-agy-sota-convergence` (reject unscoped/`ax*`, throwaway `--state-dir` on `--dry-run`, keep legacy; [ADR-0003](docs/adr/ADR-0003.md)).
5. **Anti-False-Green ([justfile](justfile)):** `uv sync --locked --group dev`, `just check`, `just security`, `just doctor`, `just plugins-validate`. Report verbatim counts/exits/blockers; never grade skips or partial runs green.
