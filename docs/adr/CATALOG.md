# Architecture Decision Record Catalog (`mac.adr.v1`)

The Mac SOTA Ecosystem (`M0`–`M7`) separates the **Upstream MADR 4.0.0 Template Format** ([adr/madr 4.0.0 template](https://github.com/adr/madr/tree/4.0.0/template)) from **Local Governance Policy Thresholds** (`mac.adr.v1` YAML frontmatter, bounded `8/8` ADR ceiling with `0` `ADR-0009`, `MAC_BROKER_PORTS=0`, and mechanized `fitness-checks`). Aligned to reconciled blueprint `ARCH-REPLACE-2026-12-12` (SHA-256 `4a757ca17a0975231610c1bd33421d7c22bc349f47f24373ac7e873bb519f55e`) and settled signed AGY PR `#99` (`c5e42eff` / root tree `dec6ba10`, manifest SHA-256 `5fb3235611d0b2bdc6ddc38d63edc87781cee06f77252890c2cc6b992fc58afa`, canonical root seal `5bcd6a6db7adca778b9314daa5e826e09dd2970f348ffd2e0c51f30faf63d9f3`; unchanged `agy-sota-practice` `v3.4.0` plugin tree `afc5f844`), bounded in-place `2026-12-12`–`2026-12-14` amendments strictly separate **Actual Current State (Observed)** from **Planned Target (Unshipped)** and carry `Date`, `Evidence`, `Consequence`, and `Revisit condition`.

**Summary:** `8/8` Accepted · `8/8` Full MADR 4.0.0 (`0` Legacy Format) · `0` Superseded · `0` `ADR-0009` · Schema: `mac.adr.v1`

| ID | Title | Layer | Status | Date | Supersedes | Superseded By |
|---|---|---|---|---|---|---|
| [ADR-0001](ADR-0001.md) | Sovereign Mac Foundation & Clean-Perspective Independence | `M0` | `accepted` | `2026-12-12` | — | — |
| [ADR-0002](ADR-0002.md) | Zero-Self-Invention & OSI Upstream-Only Convergence Contract | `M0`/`M7` | `accepted` | `2026-12-12` | — | — |
| [ADR-0003](ADR-0003.md) | General-Purpose Local Memory, Hybrid Search & Metal RAG | `M1` | `accepted` | `2026-12-12` | — | — |
| [ADR-0004](ADR-0004.md) | 7-Runtime Harness Parity & Hybrid Multi-Model Routing | `M2` | `accepted` | `2026-12-12` | — | — |
| [ADR-0005](ADR-0005.md) | Independent Mac Research Convergence & Evaluation Frameworks | `M3` | `accepted` | `2026-12-12` | — | — |
| [ADR-0006](ADR-0006.md) | Creative Studio & TouchDesigner Off-Repo MCP Plugin Architecture | `M4` | `accepted` | `2026-12-12` | — | — |
| [ADR-0007](ADR-0007.md) | Dual-Machine Federation with Noesis via Orca & Tailscale | `M5` | `accepted` | `2026-12-12` | — | — |
| [ADR-0008](ADR-0008.md) | Full Automation, Self-Healing LaunchAgents & Continuous Drift Convergence | `M6`/`M7` | `accepted` | `2026-12-12` | — | — |

## Lifecycle Policy

1. **Bounded In-Place Amendments & Supersession (`8/8` Ceiling, `0` `ADR-0009`):** Evaluate upstream replacements on technical quality and capability under Decision D3 in [ADR-0002](ADR-0002.md) and the 5-Question Zero-Self-Invention Gate (`agy-sota-convergence` `ADR-0001`). Revise owning layer records (`ADR-0001`–`ADR-0008`) in place with dated `Date` / `Evidence` / `Consequence` / `Revisit condition` blocks rather than spawning `ADR-0009`, relying on Git history for prior snapshots. Keep **Actual Current State (Observed)** strictly separated from **Planned Target (Unshipped)**, and update this catalog, Zensical navigation, contract tests, clean-install verifier, and manifest seal together.
2. **Domain Neutrality:** Every ADR in this repository stays strictly domain-neutral and portable across general software, research, and creative workflows (`MAC_BROKER_PORTS=0`).
3. **Mechanized Verification:** `tests/test_creative_plugins_and_adrs.py` validates YAML frontmatter, catalog completeness, `zensical.toml` navigation parity, and zero broken internal links on every commit.
