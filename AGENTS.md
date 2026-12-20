# Mac SOTA Ecosystem

Layer-A Apple Silicon. Extends [core/CHARTER.md](core/CHARTER.md) & [AGY guardrails](https://github.com/seathatflowsinourveins/agy-sota-convergence/blob/d4340680d3a5a6bebf821a4a8ccce162cf95bd3a/plugins/agy-sota-practice/rules/sota-harness-guardrails.md); rules: `plugins/*/rules/AGENTS.md`.

1. **Upstream-First:** Pins ([ADRs](docs/adr/CATALOG.md), `M0`-`M7`: [UPSTREAM_MAP.toml](UPSTREAM_MAP.toml), `mise.toml`, `uv.lock`); no shims; map all non-test `.py` in `[files]` + `[self_invention_debt_register]` (`ratchet_cap <= 4`, exact `max_loc`); OPA `1.23.3` (`policy/`); seal (`sync_mac_manifest.py`).
2. **Clients & Evals:** Native (ADR-0004; no OAuth proxies; Bifrost held, `Ollama`/`mlx-lm`), SDKs + `fnox` (no `.env*`), neutral SIM/PAPER evals (ADR-0002).
3. **Security & `xerj`:** `127.0.0.1` only (no Funnel/`5000`/`7000`), `MAC_BROKER_PORTS=0`, zero secrets, no Layer A/B project MCPs (ADR-0001), `/bin/bash` 3.2; scope `xerj` (`v1-mac-sota-ecosystem`/`v1-agy-sota-convergence`, `--state-dir` on `--dry-run`; ADR-0003).
4. **SOTA Substance Over Name-Only:** Upstream names/`0`-error builds never suffice; prove empirical functional substance, unobstructed ergonomic UI clarity via direct `read_file` visual audit, zero shims over OSI upstreams, & defer domain rules to Layer-B.
5. **Anti-False-Green ([justfile](justfile)):** `uv sync --locked --group dev`, `just check`, `just security`, `just doctor`, `just plugins-validate`, `pytest tests/test_zero_self_invention_py_provenance.py`; verbatim exits (no skip/partial green).
