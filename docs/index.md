# Mac SOTA Ecosystem (`M0`–`M7`)

**Sovereign, domain-neutral, zero-self-invention Apple Silicon (`arm64`) engineering, local research, and creative studio workstation.**

The Mac SOTA Ecosystem operates as an independent, offline-capable primary laptop and unbiased second-opinion reviewer (`MAC_BROKER_PORTS=0`), cleanly separated into layers `M0`–`M7` with optional Tailscale WireGuard + Orca federation to the stationary **Noesis** heavy-compute workstation.

## Sovereign Architecture (`M0`–`M7` + Optional `Noesis` Federation)

```mermaid
flowchart LR
    subgraph MAC["Mac Sovereign Workstation (Apple Silicon ARM64 · Zero Sudo · Offline-First)"]
        direction TB
        M0["M0: Toolchain & Policy (mise 18 CLIs · uv.lock · ast-grep · trivy · gitleaks · zizmor · actionlint)"]
        M1["M1: Local Memory & Metal RAG (codebase-memory · XERJ :9200 · Docling · MarkItDown · Context7 · Fetch)"]
        M2["M2: 7-Runtime Parity & Routing (AGY · Claude · Codex · OpenCode · Pi · OMP · Hermes · Gemini CLI · Bifrost v2.7.0 staged disabled · Ollama/mlx-lm)"]
        M3["M3: Research Convergence & Evals (Inspect AI :7775 · DSPy/GEPA · MLflow 3 :5250 · Optuna :8280 · marimo :2918 · SkillEvaluator · Promptfoo)"]
        M4["M4: Creative Studio Plugins (touchdesigner-sota-mcp :9981 + docs · creative-av-sota-mcp SuperCollider/Three.js/FFmpeg)"]
        M6["M6: Automation & Self-Healing (launchd org.xerj.node/org.xerj.local · org.bifrost.local staged disabled · Orca Automations · just bootstrap-full · CI)"]
        M7["M7: Living MADR 4.0 Governance (ADR-0001..ADR-0008 · Zensical :8210 · Automated Drift Watch)"]
        M0 --> M1
        M1 --> M2
        M2 --> M3
        M2 --> M4
        M0 --> M6
        M6 --> M7
    end

    subgraph M5["M5: Optional Bidirectional Remote Federation (Disabled by Default · <=1.5s Offline Fallback)"]
        direction TB
        BRIDGE["noesis-remote-bridge (Remote XERJ --no-autostart · Orca Mac v1.4.314 / WSL v1.4.304 / Win32 v1.4.295 Mac-SOTA <-> Noesis-WSL-SOTA · Mobile Relay)"]
        TS["Private Tailscale WireGuard (example.ts.net · SSH :2222 · Orca :6768 · Port-Matched HTTPS)"]
        BRIDGE --> TS
    end

    subgraph NOESIS["Noesis Stationary Compute Host (Optional Remote Target)"]
        direction TB
        NWORK["Isolated Remote Worktrees (executing project base · PR-Only Merge · Sleep-Proof systemd/tmux)"]
    end

    M2 -.-> BRIDGE
    TS -.-> NWORK
```

## Layer Summary (`M0`–`M7`)

| Layer | Responsibility | Components and operator tools | Governing ADR |
|---|---|---|---|
| **M0** | Core Toolchain, Supply Chain & Zero-Self-Invention | `mise`, `uv` (`uv.lock`), `just`, `fnox`, `age`, `prek`, `ruff`, `ty`, `ast-grep`, `gitleaks`, `trivy`, `zizmor`, `osv-scanner`, `syft`, `shellcheck`, `actionlint` | [ADR-0001](adr/ADR-0001.md), [ADR-0002](adr/ADR-0002.md) |
| **M1** | Local Memory, Code Intelligence & Metal RAG | `codebase-memory-mcp`, `XERJ` (`127.0.0.1:9200`), `Docling-MCP`, `MarkItDown-MCP`, `Context7`, SSRF-hardened `mcp-server-fetch` | [ADR-0003](adr/ADR-0003.md) |
| **M2** | Multi-Runtime Agent Parity & Local Loopback Routing | `AGY 2.40.1` / `agy 1.6.0` (`agy-sota-practice`, `/swarm`, `gemini-4-neon`/`hydrogen`/`carbon`), `Claude Code 2.1.352` (`claude-opus-5-5` default, `<= 50%` weekly cap on `claude-fable-5-2` alone, operational default `2` active accounts until more needed, `/code-review`, `/eval-builder`, `--bare`), `Codex 0.177.3` (Mac live `0.179.0`, `gpt-6.3-astra`, `codex review`/`exec`/`doctor`, `multi_agent_v2`, `goals`, `memories`), `OpenCode 2.5.1`, `Pi 1.9.0` (repo pin `1.7.0`), `OMP 19.6.0`, headless `Hermes v1.0.0`, `Gemini CLI 0.72.0` (`gemini-embedding-2`), Orca `8/7/5/3` pools + `fnox` banked API pools + loopback `omniroute-direct` (`127.0.0.1:20128`), held `maximhq/bifrost` `transports/v2.7.0`, direct `Ollama` (`127.0.0.1:11434`) / `mlx-lm` / `vLLM` | [ADR-0004](adr/ADR-0004.md) |
| **M3** | Sovereign Mac Research Convergence & Eval Loops | `Inspect AI` (`:7775`), `DSPy`/`GEPA`, `MLflow 3` (`:5250`, AirPlay-safe), `Optuna` (`:8280`), `marimo` (`:2918`), `SkillEvaluator`, `Promptfoo`, `sota_mac_genai_eval.py`, `sota_invoke_rate_snapshot.py` (`0o600` JSON + optional loopback OTel) | [ADR-0005](adr/ADR-0005.md) |
| **M4** | Creative Studio & TouchDesigner Off-Repo Plugins | `touchdesigner-sota-mcp` (`8beeeaaat/touchdesigner-mcp@2.3.0` + `@bottobot/td-mcp@2.8.0` + `gokayfem/shader-skills`), `creative-av-sota-mcp` (`SuperColliderMCP`, `threejs-devtools-mcp`, `ffmpeg-mcp-lite`, opt-in zero-telemetry `mcp-for-blender` & `ableton-mcp`) | [ADR-0006](adr/ADR-0006.md) |
| **M5** | Optional Bidirectional Federation with `Noesis` & Phone | `noesis-remote-bridge` (`disabled: true`), bidirectional Orca federation (Mac `darwin` upstream-stable `v1.4.314`, paired WSL `v1.4.304`, Win32 compat pin `v1.4.295`; `--on Noesis-WSL-SOTA` / `--on Mac-SOTA` / `--on-client Noesis-WSL-GUI`, pure native `com.stablyai.orca.serve` via `scripts/orca_mac_remote_serve.sh`), Phone E2EE v2 Relay + Push, Tailscale WireGuard (`:2222`, `:6768`, 13 HTTPS portals), bounded `noesis_dispatch.sh sync-mirror` | [ADR-0007](adr/ADR-0007.md) |
| **M6** | Zero-Touch Automation & Self-Healing LaunchAgents | macOS `launchd` agents (`127.0.0.1` loopback), `just bootstrap-full`, `doctor-mac-foundation.sh`, `macos-15` + `ubuntu-latest` CI, Dependabot | [ADR-0008](adr/ADR-0008.md) |
| **M7** | Living MADR 4.0 Governance & Strict Docs Portal | `Zensical` (`127.0.0.1:8210`, `--clean --strict`), [ADR Catalog](adr/CATALOG.md) (`mac.adr.v1`), mechanized fitness checks | [ADR-0002](adr/ADR-0002.md), [ADR-0008](adr/ADR-0008.md) |

## Quick Navigation

- Read the full [ADR Catalog](adr/CATALOG.md) for all `8/8` accepted architectural contracts.
- Bootstrap a fresh stock Apple Silicon Mac (requires only `git` and `/bin/bash`; provisions `mise` and `just` automatically):
  ```bash
  git clone https://github.com/seathatflowsinourveins/mac-sota-ecosystem.git ~/mac-sota-ecosystem
  cd ~/mac-sota-ecosystem && bash scripts/install-mac-foundation.sh --with-research --with-launchd --with-creative --with-noesis-bridge
  ```
- Re-run or validate anytime once `just` is installed via `just bootstrap-full`, `just check`, and `just doctor`.
