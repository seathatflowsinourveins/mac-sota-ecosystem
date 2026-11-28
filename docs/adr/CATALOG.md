# Architecture Decision Record Catalog (`mac.adr.v1`)

Living, evolvable MADR 4.0 decision contracts governing the **Mac SOTA Ecosystem** (`M0`–`M7`). Every ADR uses standardized `mac.adr.v1` YAML frontmatter with mechanized `fitness-checks` enforced in CI (`tests/test_creative_plugins_and_adrs.py` and `zensical build --clean --strict`). Amend or supersede any ADR whenever a superior OSI-licensed upstream emerges with empirical evidence.

**Summary:** `8/8` Accepted · `0` Superseded · Schema: `mac.adr.v1`

| ID | Title | Layer | Status | Date | Supersedes | Superseded By |
|---|---|---|---|---|---|---|
| [ADR-0001](ADR-0001.md) | Sovereign Mac Foundation & Clean-Perspective Independence | `M0` | `accepted` | `2026-11-28` | — | — |
| [ADR-0002](ADR-0002.md) | Zero-Self-Invention & OSI Upstream-Only Convergence Contract | `M0`/`M7` | `accepted` | `2026-11-28` | — | — |
| [ADR-0003](ADR-0003.md) | General-Purpose Local Memory, Hybrid Search & Metal RAG | `M1` | `accepted` | `2026-11-28` | — | — |
| [ADR-0004](ADR-0004.md) | 6-Runtime Harness Parity & Hybrid Multi-Model Routing | `M2` | `accepted` | `2026-11-28` | — | — |
| [ADR-0005](ADR-0005.md) | Independent Mac Research Convergence & Evaluation Frameworks | `M3` | `accepted` | `2026-11-28` | — | — |
| [ADR-0006](ADR-0006.md) | Creative Studio & TouchDesigner Off-Repo MCP Plugin Architecture | `M4` | `accepted` | `2026-11-28` | — | — |
| [ADR-0007](ADR-0007.md) | Dual-Machine Federation with Noesis via Orca & Tailscale | `M5` | `accepted` | `2026-11-28` | — | — |
| [ADR-0008](ADR-0008.md) | Full Automation, Self-Healing LaunchAgents & Continuous Drift Convergence | `M6`/`M7` | `accepted` | `2026-11-28` | — | — |

## Lifecycle Policy

1. **Living Contracts:** ADRs are never frozen dogma; supersede (`status: superseded`, `superseded-by: ADR-XXXX`) whenever an upstream framework replaces a prior choice cleanly.
2. **Domain Neutrality:** Every ADR in this repository stays strictly domain-neutral and portable across general software, research, and creative workflows (`MAC_BROKER_PORTS=0`).
3. **Mechanized Verification:** `tests/test_creative_plugins_and_adrs.py` validates YAML frontmatter, catalog completeness, `zensical.toml` navigation parity, and zero broken internal links on every commit.
