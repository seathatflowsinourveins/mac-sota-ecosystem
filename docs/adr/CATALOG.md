# Architecture Decision Record Catalog (`mac.adr.v1`)

The Mac SOTA Ecosystem (`M0`–`M7`) follows [MADR 4.0.0](https://github.com/adr/madr/releases/tag/4.0.0) with a local `mac.adr.v1` profile that defines the YAML frontmatter and fitness checks. Each ADR lists its verification steps under `fitness-checks`.

**Summary:** `8/8` Accepted · `0` Superseded · Schema: `mac.adr.v1`

| ID | Title | Layer | Status | Date | Supersedes | Superseded By |
|---|---|---|---|---|---|---|
| [ADR-0001](ADR-0001.md) | Sovereign Mac Foundation & Clean-Perspective Independence | `M0` | `accepted` | `2026-11-28` | — | — |
| [ADR-0002](ADR-0002.md) | Zero-Self-Invention & OSI Upstream-Only Convergence Contract | `M0`/`M7` | `accepted` | `2026-12-11` | — | — |
| [ADR-0003](ADR-0003.md) | General-Purpose Local Memory, Hybrid Search & Metal RAG | `M1` | `accepted` | `2026-11-28` | — | — |
| [ADR-0004](ADR-0004.md) | 7-Runtime Harness Parity & Hybrid Multi-Model Routing | `M2` | `accepted` | `2026-12-11` | — | — |
| [ADR-0005](ADR-0005.md) | Independent Mac Research Convergence & Evaluation Frameworks | `M3` | `accepted` | `2026-12-11` | — | — |
| [ADR-0006](ADR-0006.md) | Creative Studio & TouchDesigner Off-Repo MCP Plugin Architecture | `M4` | `accepted` | `2026-11-28` | — | — |
| [ADR-0007](ADR-0007.md) | Dual-Machine Federation with Noesis via Orca & Tailscale | `M5` | `accepted` | `2026-12-11` | — | — |
| [ADR-0008](ADR-0008.md) | Full Automation, Self-Healing LaunchAgents & Continuous Drift Convergence | `M6`/`M7` | `accepted` | `2026-12-11` | — | — |

## Lifecycle Policy

1. **Amendments and supersession.** Evaluate upstream replacements on technical quality and capability under Decision D3 in [ADR-0002](ADR-0002.md). Record the evidence for a change. When a new ADR replaces an existing one, set the earlier record’s `status` to `superseded` and link the two records through `superseded-by` and `supersedes`. Update this catalog, the Zensical navigation, and the accepted-record checks in the contract tests, clean-install verifier, and manifest generator before resealing the manifest.
2. **Domain Neutrality:** Every ADR in this repository stays strictly domain-neutral and portable across general software, research, and creative workflows (`MAC_BROKER_PORTS=0`).
3. **Mechanized Verification:** `tests/test_creative_plugins_and_adrs.py` validates YAML frontmatter, catalog completeness, `zensical.toml` navigation parity, and zero broken internal links on every commit.
