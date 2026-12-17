# Mac SOTA Ecosystem

Layer-A Apple Silicon. Extends [core/CHARTER.md](core/CHARTER.md) & [AGY guardrails](https://github.com/seathatflowsinourveins/agy-sota-convergence/blob/1cda3d75cafb6491ceb4b8b856e9832aad536efb/plugins/agy-sota-practice/rules/sota-harness-guardrails.md); rules: `plugins/*/rules/AGENTS.md`.

1. **Upstream-First:** Pins ([ADRs](docs/adr/CATALOG.md), `M0`-`M7`: [UPSTREAM_MAP.toml](UPSTREAM_MAP.toml), `mise.toml`, `uv.lock`); no shims; retire overlap & seal (`sync_mac_manifest.py`).
2. **Clients & Evals:** Native ([ADR-0004](docs/adr/ADR-0004.md); no OAuth proxies; Bifrost held, `Ollama`/`mlx-lm`), SDKs + `fnox` (no `.env*`), domain-neutral SIM/PAPER evals ([ADR-0002](docs/adr/ADR-0002.md)).
3. **Security & `xerj`:** `127.0.0.1` only (no Funnel/`5000`/`7000`), `MAC_BROKER_PORTS=0`, zero secrets, no project MCPs in Layer A/B ([ADR-0001](docs/adr/ADR-0001.md)), `/bin/bash` 3.2; scope `xerj` (`v1-mac-sota-ecosystem`/`v1-agy-sota-convergence`, `--state-dir` on `--dry-run`; [ADR-0003](docs/adr/ADR-0003.md)).
4. **SOTA Substance Over Name-Only:** Upstream names/`0`-error builds never suffice; prove empirical functional substance, unobstructed ergonomic UI clarity via direct `read_file` visual audit, zero shims over OSI upstreams, & defer domain rules to Layer-B.
5. **Anti-False-Green ([justfile](justfile)):** `uv sync --locked --group dev`, `just check`, `just security`, `just doctor`, `just plugins-validate`; verbatim counts/exits (never grade skips/partial green).
