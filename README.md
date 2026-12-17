# Mac SOTA Ecosystem (`seathatflowsinourveins/mac-sota-ecosystem`)

Sovereign, domain-neutral, zero-self-invention **Apple Silicon (`arm64`) Agent Harness, Local Metal RAG, Creative Studio & Dual-Machine Research Convergence** ecosystem.

Built to stand completely on its own — serving as both the owner's daily portable workstation (creative TouchDesigner/audio/WebGPU + general software & research) and an unbiased, clean-perspective second-opinion coordinator federated optionally over Tailscale with the heavy-compute **Noesis** workstation.

## One-Command Zero-Touch Mac Bootstrap

On a fresh stock Apple Silicon Mac (requires only `git` and `/bin/bash`; provisions `mise`, `uv`, `just`, runtimes, plugins, and LaunchAgents automatically):

```bash
git clone https://github.com/seathatflowsinourveins/mac-sota-ecosystem.git ~/mac-sota-ecosystem && cd ~/mac-sota-ecosystem && bash scripts/install-mac-foundation.sh --with-research --with-launchd --with-creative --with-noesis-bridge
```

Or install only the minimal Layer-A general foundation + research RAG plugin (zero creative or Noesis bridge plugins):

```bash
bash scripts/install-mac-foundation.sh
```

Once `mise` and `just` are installed, you can re-run idempotent updates anytime via `just bootstrap-full` or `just bootstrap`. To update the pinned practice plugin on a provisioned Mac, run `/bin/bash scripts/install-mac-foundation.sh --practice-only`. The installer uses the same verified checkout, native AGY install, rollback and commit stamp as bootstrap.

## Sovereign Architecture (`M0`–`M7`)

- **Clean-Perspective Independence (`ADR-0001` & [`SECURITY.md`](SECURITY.md)):** `MAC_BROKER_PORTS=0`, zero trading rules/MCPs/env in global scope, per-host memory isolation, and zero hardcoded Linux paths.
- **Layer A — Global General Foundation (`core/`, `mise.toml`, `launchd/`):**
  - Single canonical domain-neutral charter (`~/.agents/CHARTER.md`, `<=30L / <=1,200c`) and skill root (`~/.agents/skills`) wired via `5` charter symlinks (`~/.gemini/GEMINI.md` shared by Antigravity & Gemini CLI, plus Claude Code, Codex, OpenCode, Pi) and `4` skill symlinks (plus canonical `~/.gemini/skills -> ~/.agents/skills` parity) across **7 kept native runtimes** (`Antigravity 2.40.1` / `agy 1.5.30` with retained `1.5.22` in `mise` `prune.exclude` & `/swarm` `gemini-4-neon`/`hydrogen`/`carbon`, `Claude Code 2.1.348` [cleared `2.1.337`, `claude-opus-5-5` default, `<= 50%` weekly cap on `claude-fable-5-2` alone, current operational default of `2` active accounts until more are needed, `/code-review`, `/eval-builder`, `--bare`], `Codex 0.177.3` + `gpt-6.3-astra` Standard service & `codex review`/`exec`/`doctor`/`multi_agent_v2`/`goals`/`memories`, `OpenCode 2.5.1`, `Pi 1.9.0` [repo pin `1.7.0`], `OMP 19.6.0`, headless `Hermes v1.0.0`, plus interactive `Gemini CLI 0.72.0` & `gemini-embedding-2`). Governed by Orca (`1.4.308`) managed account pools (`8` Claude / `7` Codex / `5` AGY / `3` OpenCode), `fnox` (`1.51.0`) `age`-encrypted banked API pools, and loopback API-key-only OmniRoute (`127.0.0.1:20128`).
  - Layer-A global stdio MCP templates (`core/mcp_config.global.json.template` and `core/runtime-configs/codex-config.toml.template`) declare **2 global stdio MCPs**: `codebase-memory-mcp` (`v0.12.1` via `mise` GitHub backend `github:DeusData/codebase-memory-mcp@v0.12.1`) and native ARM64 `xerj` (`v1.0.0-rc.105`, loopback `127.0.0.1:9200`, SHA-256 + exact `--version` verified; Layer-A CLI/MCP consumers pin explicit repo scopes `v1-mac-sota-ecosystem` and `v1-agy-sota-convergence`, keep legacy `ax` / `agy-convergence` / `mac-sota-ecosystem` indices untouched, pass a throwaway `--state-dir` on `xerj autoindex --dry-run`, and reject unscoped/`ax*` calls as single-project evidence per [ADR-0003](docs/adr/ADR-0003.md)). On the live Mac workstation, Antigravity runs **4 active MCP servers** (`codebase-memory-mcp`, `xerj`, `context7`, `parallel` — distinct from `agy-sota-convergence` `ADR-0007`'s `<= 3` eager tool-schema ceiling, with `0` live eager schemas on Mac, and excluding disabled `general-research-rag`), while live host Codex `[mcp_servers.*]` may add operator-enabled domain-neutral entries beyond the 2-server repo template.
  - Local loopback model routing (`scripts/model_router_probe.sh` + `core/runtime-configs/local-models.example.toml`): Apache-2.0 `maximhq/bifrost` (`transports/v2.7.0`, `127.0.0.1:8080`, staged disabled before launch with zero admitted gateway inference pending an upstream control to disable its Codex WebSocket relay; local Ollama/vLLM config validated offline only) -> active direct Apple Silicon `Ollama` (`nemotron-3.5-embed:8b-q8_0`, `127.0.0.1:11434`) / `mlx-lm`. An approved offline workload may use direct vLLM when a compatible loopback server on the executing host serves the requested model. Interactive CLIs retain native OAuth; consumer-OAuth proxying remains hard-banned, while Lane-2 `banked_api` workloads admit seamless switching between direct official provider SDKs and loopback API-key-only `omniroute-direct` (`http://127.0.0.1:20128`, `OMNIROUTE_EMERGENCY_FALLBACK=false`, zero combo routing; see [ADR-0004](docs/adr/ADR-0004.md)).
- **Layer B — Toggleable Off-Repo AGY Plugins (`plugins/`):**
  1. `general-research-rag` *(off-repo research plugin bundle; disabled on live Mac and excluded from the enabled Mac MCP list)*: native `XERJ` (`127.0.0.1:9200`), `Context7` (`4.9.1`), `Docling-MCP` (`3.5.1` MPS), `MarkItDown-MCP` (`0.0.1a9`), SSRF-hardened `mcp-server-fetch` (`2026.11.27`).
  2. `touchdesigner-sota-mcp` *(creative, disabled by default)*: MIT `8beeeaaat/touchdesigner-mcp` (`2.3.0`, `127.0.0.1:9981`) + offline `@bottobot/td-mcp` (`2.8.0`) + GLSL shader skills (with opt-in `Embody` & Derivative Official `TDMCP` variants).
  3. `creative-av-sota-mcp` *(disabled by default)*: MIT `SuperColliderMCP`, `threejs-devtools-mcp`, `ffmpeg-mcp-lite` (+ opt-in telemetry-disabled Blender & Ableton launchers).
  4. `noesis-remote-bridge` *(disabled by default)*: Tailscale remote Noesis XERJ (`--no-autostart`, `<=1.5s` offline fallback) + bidirectional Orca federation (Mac `darwin` upstream-stable `v1.4.308`, paired WSL `1.4.304`, Win32 compat pin `1.4.295`; `Mac-SOTA` <-> `Noesis-WSL-SOTA` `:6768`, `--on-client` bot mail, Phone E2EE v2 Relay/Push) + `systemd-run` / `tmux` sleep-proof dispatch. Jobs use the executing WSL profile and selected project, including its worktree base override and nesting setting. See [ADR-0007](docs/adr/ADR-0007.md) for the headless and GUI observations and the pending ext4 migration.
- **Independent Research Convergence & Evals (`M3`, `pyproject.toml`, `scripts/research_portals.sh`, `evals/`):**
  - Pure-OSI `uv.lock` (`dev` + `research` groups: `inspect-ai`, `dspy`, `gepa`, `mlflow`, `optuna`, `optuna-dashboard`, `marimo`, `polars`, `duckdb`, `pydantic`), paired with isolated `skillevaluator` (`uv tool install` so `uv.lock` stays free of banned packages) and Node CLI `promptfoo` (`mise use -g "npm:promptfoo@0.127.0"`) backing the `4/4` hermetic repo regression suite (`evals/promptfoo_mac_eval.yaml`: `mac-eval-01`..`04`; distinct from the `5/5` live host suite).
  - AirPlay-safe passwordless Mac loopback portals (`CONVERGENCE_PORT_OFFSET=200`: `Zensical :8210`, `MLflow :5250`, `Optuna :8280`, `Inspect :7775`, `marimo --no-token :2918`; hard fail-closed refusal of macOS AirPlay ports `5000`/`7000`).
  - Standalone multi-runtime convergence loop (`just converge`) and `Inspect AI` harness evals (`just eval`).
- **Full Automation & Living ADRs (`M7`, `launchd/`, `docs/adr/ADR-0001..0008.md`, `.github/workflows/`):**
  - Strictly 2 native loopback-only `launchd` user agent templates: upstream native `org.xerj.node` on `127.0.0.1:9200` (preserved when present/loaded; `org.xerj.local` template is a fallback only when `org.xerj.node` is absent) + `org.bifrost.local` on `127.0.0.1:8080` (staged `Disabled=true` / not bootstrapped on `v2.7.0` pending upstream Codex relay control); scheduled audits run via native Orca automations and GitHub Actions (zero custom `com.mac-sota.*` cron or retired `org.omniroute.local` LaunchAgents; on-demand API-key-only loopback `omniroute-direct` runs without adding a 3rd LaunchAgent).
  - Dual-OS CI (`ubuntu-latest` + native Apple Silicon `macos-15`), weekly upstream drift detection, and `Dependabot`.

## Essential Commands

```bash
just doctor            # Read-only MAC_BROKER_PORTS=0, loopback, charter, XERJ & plugin audit
just check             # Full lint, typecheck, ast-grep, manifest sync, Zensical strict, shellcheck, actionlint, pytest & gitleaks
just security          # Gitleaks, Zizmor (offline), actionlint, and Trivy vuln/secret/misconfig/SPDX scan
just research-up       # Start AirPlay-safe Mac loopback research portals
just converge          # Run multi-runtime read-only convergence loop in isolated /tmp worktree
just noesis-probe      # Check hybrid model router + Noesis Tailscale reachability (<=1.5s)
just orca-remote-plan  # Preview hardened native Mac Orca v1.4.308 remote serve plan (--refuse-public)
```
