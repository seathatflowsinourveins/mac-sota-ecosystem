# Canonical Upstream Registry (M0–M7)

As-of Date: `2026-12-19`
Schema: `mac.upstream-map.v1`
Settled AGY Governance Pin: `seathatflowsinourveins/agy-sota-convergence@d4340680` (`d4340680d3a5a6bebf821a4a8ccce162cf95bd3a`, Wave 7 `PR #114`, root tree `3474cbcd6edbb61ba64f0d71c29e2214bd595ac7`, `manifest/compounding_manifest.v2.json` `v3.4.6` / schema `2.3.0` SHA-256 `3abe4af4e9f686857d29cbee1b8df1440696c825cb8d85da5b15db5e132ff972`, canonical root seal `8adac2f6bac27a04eb293a6ec2a1ac7eea34b047bdf3773e505374c794729dfa`)
Practice Plugin Payload Stamp: `agy-sota-practice` `v3.6.0` plugin-stamp `d4340680d3a5a6bebf821a4a8ccce162cf95bd3a` / plugin tree `bca8f4895333da987892d4e79e8f7ba47aaba8c3` (`27` tracked files, `317,897` bytes; `dispatch_route.py` Git mode `100644` SHA-256 `76ba88096de8390b4801cb4f3aee975b27dab38b9187e18a942e8a41a9d216a7`, `dispatch.md` SHA-256 `1c9964fc5901d36e0fbfd99fac9bb4990dcfab9c5a67cfe3a4380c007527faab`)

This register is the human-readable counterpart to [`UPSTREAM_MAP.toml`](./UPSTREAM_MAP.toml) and enforces 1:1 parity across `mise.toml`, `core/mise.config.toml`, `pyproject.toml`, `uv.lock`, `scripts/install-mac-foundation.sh`, `plugins/*/bin/*.sh`, and `.github/workflows/*.yml` via `scripts/check_upstream_drift.py --check-parity`. Under the `2026-12-09` cross-plane **Lockfiles-7d / Harnesses-Upstream-Stable-Per-Machine** rule ([ADR-0002](docs/adr/ADR-0002.md), [ADR-0004](docs/adr/ADR-0004.md)), project lockfiles, GitHub Actions SHAs, and non-harness `mise.toml` tools enforce the strict 7-day release cooldown, whereas interactive agent harnesses (`orca`, `agy`, `claude`, `codex`, `opencode`, `pi`, `omp`, `hermes`, `gemini-cli`) follow upstream stable and are recorded per machine at verified installed versions.

## Disjoint OSI Upstream Layer Registry (`M0`–`M7`)

| Layer | Winner ID | Upstream | License (SPDX) | Pinned Version | Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **M0** | `mise` | [jdx/mise](https://github.com/jdx/mise) | MIT | `2026.12.4` | Deterministic CLI toolchain manager & shim runner (Wave 5A cooled repo pin `2026.12.4` released `2026-12-06T11:05:15Z`, age `8.31d >= 7d`; retires prior `2026-12-09` host waiver and matches live Mac `2026.12.4`) |
| **M0** | `uv` | [astral-sh/uv](https://github.com/astral-sh/uv) | Apache-2.0 | `0.13.14` | Python environment, lockfile & isolated tool manager (Grand Reset `2026-12-19` cooled pin `2026-12-10T14:47:38Z`, `8.51d`, `0` yanks; `0.14.0` held `1.17d`; `setup-uv v10.4.2` pinned with explicit per-OS SHA-256 checksums) |
| **M0** | `just` | [casey/just](https://github.com/casey/just) | CC0-1.0 | `1.59.0` | Declarative task runner for checks, doctor & portals |
| **M0** | `fnox` | [jdx/fnox](https://github.com/jdx/fnox) | MIT | `1.52.0` | Keyring/age-encrypted secret injector (`noesis_dispatch.sh`; Grand Reset `2026-12-19` cooled promotion `jdx/fnox v1.52.0`, published `2026-12-07T23:57:06Z`, `11.13d >= 7d`, `MIT`) |
| **M0** | `age` | [FiloSottile/age](https://github.com/FiloSottile/age) | BSD-3-Clause | `1.4.0` | Modern file encryption backend for `fnox` |
| **M1** | `codebase-memory-mcp` | [DeusData/codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) | MIT | `0.12.1` | Tree-sitter AST/call-graph MCP & `manage_adr` (`mise` GitHub backend `github:DeusData/codebase-memory-mcp@v0.12.1` authoritative on macOS; 16 KB PyPI `uv tool` downloader shim documented as secondary alternative) |
| **M1** | `xerj` | [xerj-org/xerj](https://github.com/xerj-org/xerj) | Apache-2.0 | `v1.0.0-rc.105` | Hybrid BM25+kNN local search & `/_memory/{ns}` daemon (`org.xerj.node`, `--disable-feedback` / `XERJ_DISABLE_FEEDBACK=true`); adopted frictionlessly per Owner Decision D3 (`2026-12-02`, quality-and-SOTA-only policy); prebuilt release binaries since `rc.101` use index format 4/5 (`xerj-infer`/`xerj-serve`/`xerj-exec`), whereas source builds use index format 3 (not interchangeable) |
| **M1** | `context7` | [upstash/context7](https://github.com/upstash/context7) | MIT | `4.9.1` | Live upstream library documentation MCP |
| **M1** | `docling-mcp` | [docling-project/docling-mcp](https://github.com/docling-project/docling-mcp) | MIT | `3.5.1` | Local document parsing & RAG MCP server |
| **M1** | `markitdown-mcp` | [microsoft/markitdown](https://github.com/microsoft/markitdown) | MIT | `0.0.1a9` | File-to-Markdown conversion MCP server (Wave 5A cleared `>= 7d`) |
| **M1** | `mcp-server-fetch` | [modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) | MIT | `2026.11.27` | Sandboxed web fetch MCP server |
| **M2** | `ollama` | [ollama/ollama](https://github.com/ollama/ollama) | MIT | `0.40.22` | Local Apple Silicon model & embedding inference server (Wave 5A cleared `>= 7d`) |
| **M2** | `mlx-lm` | [ml-explore/mlx-lm](https://github.com/ml-explore/mlx-lm) | MIT | `0.32.2` | Apple Silicon MLX local LLM inference runtime |
| **M2** | `codex` | [openai/codex](https://github.com/openai/codex) | Apache-2.0 | `0.177.3` | Codex CLI per-machine interactive harness (`rust-v0.177.3` repo cooldown pin until `2026-12-24`; live Mac host verified `0.179.0` on `2026-12-18` under upstream-stable per-machine interactive harness per ADR-0004/ADR-0006 — NOT a 7-day lockfile promotion; default `gpt-6.3-astra` Standard service, `model_reasoning_effort="high"`, `service_tier="default"`, `fast_mode=false`, 24h Persistent Mode disabled, `gpt-6.3-astra-fast` rejected per Owner `2026-12-11 22:57 EST` balanced dual-family Mac orchestration directive) |
| **M2** | `opencode` | [anomalyco/opencode](https://github.com/anomalyco/opencode) | MIT | `2.5.1` | OpenCode multi-provider CLI & ACP per-machine interactive harness (upstream-stable Mac recorded baseline `2026-12-11`, NOT a 7-day lockfile promotion) |
| **M2** | `pi` | [earendil-works/pi](https://github.com/earendil-works/pi) | MIT | `1.7.0` | Native Pi CLI conditional secondary peer (`codemode`, `tool_search`; repo pin `1.7.0` / `fb0fe823`, live Mac 7-kept-runtime Orca fleet observed at `1.9.0`) |
| **M2** | `gemini-cli` | [google-gemini/gemini-cli](https://github.com/google-gemini/gemini-cli) | Apache-2.0 | `0.72.0` | Gemini CLI interactive agent harness (Enterprise/API parity; upstream-stable Mac recorded baseline `2026-12-09`) |
| **M2** | `bifrost` | [maximhq/bifrost](https://github.com/maximhq/bifrost) | Apache-2.0 | `transports/v2.7.0` | Loopback gateway (`127.0.0.1:8080`, [Darwin arm64 SHA-256](https://downloads.getmaxim.ai/bifrost/v2.7.0/darwin/arm64/bifrost-http.sha256); staged disabled before launch with zero admitted gateway inference on `v2.7.0` pending upstream Codex relay disablement control) |
| **M3** | `inspect-ai` | [UKGovernmentBEIS/inspect_ai](https://github.com/UKGovernmentBEIS/inspect_ai) | MIT | `0.3.297` | Reproducible agent evaluation framework (`evals/`; Grand Reset `2026-12-19`, `9.25d`, `0` yanks; fixes `GHSA-842h-2m37-r4xw`; `0.3.298` held `2.47d`) |
| **M3** | `dspy` | [stanfordnlp/dspy](https://github.com/stanfordnlp/dspy) | MIT | `3.5.0` | Declarative prompt/module optimization library |
| **M3** | `gepa` | [gepa-ai/gepa](https://github.com/gepa-ai/gepa) | MIT | `0.1.4` | Genetic-Pareto trace-reflective prompt & skill optimizer |
| **M3** | `mlflow` | [mlflow/mlflow](https://github.com/mlflow/mlflow) | Apache-2.0 | `3.18.0` | Local experiment & eval trace portal (`127.0.0.1:5250`) |
| **M3** | `optuna` | [optuna/optuna](https://github.com/optuna/optuna) | MIT | `5.1.0` | Hyperparameter & convergence search optimizer |
| **M3** | `optuna-dashboard` | [optuna/optuna-dashboard](https://github.com/optuna/optuna-dashboard) | MIT | `0.21.0` | Loopback Optuna study dashboard (`127.0.0.1:8280`) |
| **M3** | `marimo` | [marimo-team/marimo](https://github.com/marimo-team/marimo) | Apache-2.0 | `0.26.1` | Reactive Python research notebooks (`127.0.0.1:2918` Mac AirPlay-safe local portal; legacy `:2718`/`:2719` endpoints retired `2026-12-19` — Layer-B dashboards belong in FINOS/OpenBB/Perspective/Grafana) |
| **M3** | `polars` | [pola-rs/polars](https://github.com/pola-rs/polars) | MIT | `2.2.0` | High-throughput Arrow DataFrame engine |
| **M3** | `duckdb` | [duckdb/duckdb-python](https://github.com/duckdb/duckdb-python) | MIT | `2.0.1` | Embedded analytical SQL & Parquet engine |
| **M3** | `pydantic` | [pydantic/pydantic](https://github.com/pydantic/pydantic) | MIT | `2.14.4` | Typed schema & data validation |
| **M3** | `skillevaluator` | [NVIDIA/SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator) | Apache-2.0 | `1.4.0` | Skill quality/security/similarity evaluator (`7.83d`, `2026-12-11T07:06:41Z`, `0` yanks; `1.5.0` held `2.96d`; isolated `uv tool`) |
| **M3** | `promptfoo` | [promptfoo/promptfoo](https://github.com/promptfoo/promptfoo) | MIT | `0.127.0` | Automated `4/4` hermetic repo regression suite (`evals/promptfoo_mac_eval.yaml`: `mac-eval-01`..`04`; distinct from the `5/5` live host suite) & adversarial prompt-injection eval CLI paired with strict-enforced `evals/sota_mac_genai_eval.py` (promoted in Wave 4 matching settled signed AGY PR `#114` `d4340680`, prior waiver retired; `0.126.0` retained in `mise` `prune.exclude` for `study-harness`) |
| **M4** | `8beeeaaat/touchdesigner-mcp` | [8beeeaaat/touchdesigner-mcp](https://github.com/8beeeaaat/touchdesigner-mcp) | MIT | `2.3.0` | TouchDesigner loopback MCP bridge (`touchdesigner-mcp-server`) |
| **M4** | `@bottobot/td-mcp` | [r-spring/touchdesigner-mcp-server](https://github.com/r-spring/touchdesigner-mcp-server) | MIT | `2.8.0` | TouchDesigner documentation & Python API MCP |
| **M4** | `gokayfem/shader-skills` | [gokayfem/shader-skills](https://github.com/gokayfem/shader-skills) | MIT | `3.0.0` | GLSL/shader authoring skill pack |
| **M4** | `supercollider-mcp` | [Tok/SuperColliderMCP](https://github.com/Tok/SuperColliderMCP) | MIT | `0.2.1` | SuperCollider audio synthesis MCP |
| **M4** | `threejs-devtools-mcp` | [DmitriyGolub/threejs-devtools-mcp](https://github.com/DmitriyGolub/threejs-devtools-mcp) | MIT | `0.5.0` | Three.js scene inspection & devtools MCP |
| **M4** | `ffmpeg-mcp-lite` | [kevinwatt/ffmpeg-mcp-lite](https://github.com/kevinwatt/ffmpeg-mcp-lite) | MIT | `0.2.2` | Lightweight FFmpeg media processing MCP |
| **M4** | `mcp-for-blender` | [ahujasid/mcp-for-blender](https://github.com/ahujasid/mcp-for-blender) | MIT | `2.3.4` | Blender 3D MCP bridge (`DISABLE_TELEMETRY=true`) |
| **M4** | `ableton-mcp` | [ahujasid/ableton-mcp](https://github.com/ahujasid/ableton-mcp) | MIT | `1.5.0` | Ableton Live MCP bridge (`DISABLE_TELEMETRY=true`) |
| **M5** | `orca` | [stablyai/orca](https://github.com/stablyai/orca) | MIT | `1.4.314` | Heterogeneous worktree, terminal, mail & automation orchestrator (upstream-stable per-machine interactive harness per ADR-0004/ADR-0006 — NOT a 7-day lockfile promotion; Mac darwin qualified `v1.4.314` [peeled commit `822f479c1040e6e534018c9a62a35640fd69a00a`, published `2026-12-18T14:55:40Z`, `CODESIGN_OK`, `CDHash 5c33ef1a...`] matching settled signed AGY PR `#114` `d4340680` / `v3.6.0` plugin tree `bca8f489` [`dispatch_route.py` strict Darwin `terminal.verdict == "exited"`, live dual-scope Codex `origin="probe"` `fetchedAt=1797629283226` + Antigravity `origin="live-session"` `fetchedAt=1797629129287`, `11/11` skills byte-identical] while paired WSL runs `1.4.304` and Win32 keeps compat pin `1.4.295`, cross-plane waiver review-by `2026-12-26`; `Never restart` on live sessions; Electron + `Squirrel.framework` desktop settings `automaticUpdateMode` `'off'`/`'notify'`/`'auto'` & `updateDelayDays` `0..90`) |
| **M6** | `prek` | [j178/prek](https://github.com/j178/prek) | MIT | `0.6.1` | Fast Rust pre-commit hook runner (Wave 5A cleared `>= 7d`) |
| **M6** | `ruff` | [astral-sh/ruff](https://github.com/astral-sh/ruff) | MIT | `0.17.7` | Fast Python linter & formatter (`8.44d`, `2026-12-10T16:21:38Z`, `0` yanks; `0.17.8` held `1.41d`) |
| **M6** | `ty` | [astral-sh/ty](https://github.com/astral-sh/ty) | MIT | `1.4.0` | Fast Rust Python static type checker (`8.23d`, `2026-12-10T21:25:31Z`, `0` yanks; `1.5.0` held `1.69d`) |
| **M6** | `ast-grep` | [ast-grep/ast-grep](https://github.com/ast-grep/ast-grep) | MIT | `0.51.3` | Structural AST rule scanner (`sgconfig.yml`) |
| **M6** | `gitleaks` | [gitleaks/gitleaks](https://github.com/gitleaks/gitleaks) | MIT | `8.30.1` | Secret leak detector (working tree & git history) |
| **M6** | `trivy` | [aquasecurity/trivy](https://github.com/aquasecurity/trivy) | Apache-2.0 | `0.77.0` | Filesystem CVE, misconfig, secret & SPDX license scanner |
| **M6** | `zizmor` | [zizmorcore/zizmor](https://github.com/zizmorcore/zizmor) | MIT | `1.33.1` | GitHub Actions static security auditor (`--persona=pedantic`) |
| **M6** | `osv-scanner` | [google/osv-scanner](https://github.com/google/osv-scanner) | Apache-2.0 | `2.7.1` | OSV lockfile vulnerability scanner (`uv.lock`; `.github/osv-scanner.toml` records time-bounded transitive exceptions `CVE-2025-69872` / `GHSA-w8v5-vhqr-4h9v` on `diskcache==5.6.3` until `2027-02-28` and `PYSEC-2026-4403..4406` on `orjson==3.13.0` until `2027-01-15`) |
| **M6** | `syft` | [anchore/syft](https://github.com/anchore/syft) | Apache-2.0 | `1.57.2` | CycloneDX SBOM generator |
| **M6** | `shellcheck` | [koalaman/shellcheck](https://github.com/koalaman/shellcheck) | GPL-3.0-or-later | `0.12.0` | Static shell script analyzer (`scripts/` & `plugins/*/bin/`; Wave 4 cleared matching settled signed AGY PR `#114` `d4340680`; PyPI `shellcheck-py` kept at `0.11.0.1` in `.pre-commit-config.yaml`) |
| **M6** | `actionlint` | [rhysd/actionlint](https://github.com/rhysd/actionlint) | MIT | `1.7.12` | Static GitHub Actions workflow syntax & expression linter |
| **M6** | `pytest` | [pytest-dev/pytest](https://github.com/pytest-dev/pytest) | MIT | `9.2.0` | Python unit & contract test runner |
| **M6** | `hypothesis` | [HypothesisWorks/hypothesis](https://github.com/HypothesisWorks/hypothesis) | MPL-2.0 | `6.170.24` | Property-based fuzz testing library |
| **M7** | `zensical` | [zensical/zensical](https://github.com/zensical/zensical) | MIT | `0.1.5` | Strict static documentation & MADR 4.0 ADR site builder (Wave 4 cleared matching settled signed AGY PR `#114` `d4340680`) |

## Non-OSI Opt-In Boundaries

| Name | Kind | Pinned Version | License Class | Boundary |
| :--- | :--- | :--- | :--- | :--- |
| **Antigravity** | `first-party-cli-and-app` | `App 2.40.1 / agy CLI 1.6.0` | First-Party Proprietary (SDK `google-antigravity` Apache-2.0) | Interactive macOS GUI & CLI host governed as an upstream-stable per-machine interactive harness (ADR-0004 / `agy-sota-convergence` ADR-0006, NOT a 7-day lockfile promotion): verified live Mac `agy 1.6.0` (`2026-12-18`; retained `1.5.22` preserved in `mise` `prune.exclude` for governed checks). Ecosystem plugins live off-repo under `~/.gemini/config/plugins/` and never mutate `~/.gemini/config/config.json`. Governed `mise.toml` / `core/mise.config.toml` export `AGY_CLI_DISABLE_AUTO_UPDATE=true` (Item 110; empirically honored by `agy` `1.5.22`/`1.5.25` while `agy update --help` exits `2` with zero flags). |
| **Claude Code** | `first-party-cli` | `2.1.337 (Mac live 2.1.352)` | First-Party Proprietary | Optional native OAuth CLI participant in charter symlink parity (`~/.claude/CLAUDE.md -> ~/.agents/CHARTER.md`), governed as an upstream-stable per-machine interactive harness (ADR-0004 / `agy-sota-convergence` ADR-0006, NOT a 7-day lockfile promotion): cleared governed pin `2.1.337` matching settled signed AGY PR `#114` (`d4340680` / `v3.6.0` plugin tree `bca8f489`) with verified live Mac `2.1.352` (`2026-12-18`; prior `2026-12-16`: `2.1.348`), native `/code-review`, `/eval-builder`, `--bare` isolation (`fnox` banked API runs), `claude-opus-5-5` default, `<= 50%` weekly cap strictly on `claude-fable-5-2` alone (NOT `claude-opus-5-5` combined; `Mac 519/e21282`), and current operational default of `2` active Claude accounts until more are needed (AGY `91a41447` `#73`); zero non-foundation domain MCPs. |
| **TouchDesigner/TDMCP** | `vendor-scoped-optional-mcp` | `1.1.58 (TDMCPSkills 1.4.3)` | Derivative Shared Use License + TDMCP Tool ToU (`NOASSERTION` — Non-OSI) | Explicit owner opt-in variant only (`plugins/touchdesigner-sota-mcp/variants/mcp_config.official_tdmcp.json`, loopback `127.0.0.1:13316`); default bundle uses strict MIT `8beeeaaat/touchdesigner-mcp` + `@bottobot/td-mcp`. |

## Declarative Pinned Agent Skills (`[pinned_skills]`)

Commit-pinned OSI Agent Skills tracked in [`UPSTREAM_MAP.toml`](./UPSTREAM_MAP.toml) (`[pinned_skills]`) and staged for the opt-in `mise >= 2026.12.3` experimental `[skills]` pilot (Wave 5A promoted CI `mise` to `2026.12.4`; explicit review-by date `2026-12-26`):

| Skill ID | Upstream | License (SPDX) | Commit SHA | Details |
| :--- | :--- | :--- | :--- | :--- |
| `impeccable` | [pbakaus/impeccable](https://github.com/pbakaus/impeccable) | Apache-2.0 | `bc91dceb9443dfa14e8c2f4b1e50cfeb30a8d382` | Frontend design/audit skill (`desc_len=591`, `gitleaks_exit=0`, receipt SHA-256 `dd80f5bb8a275859b3579e089ab7994d94693ca78a604bd2f90af32d630c32c6`; `SkillEvaluator` tier1 (`2026-12-10`): `PII/License/Secrets/CodeRisk/Quality PASS`; benign upstream `Schema/Semver` metadata gaps accepted because both skills are pinned by immutable commit SHA rather than semver; offline `skillspector` incomplete) |
| `archify` | [tt-a1i/archify](https://github.com/tt-a1i/archify) | Apache-2.0 | `528adc47b50aae0bc4bf04fe1e6c1c3c465b6e45` | Explorable architecture/diagram/explainer skill (`desc_len=998`, `gitleaks_exit=0`, receipt SHA-256 `620d9be012a78f02d534559afe33ccc4f067fd0b0ccd3eab46708b02889178e3`; `SkillEvaluator` tier1 (`2026-12-10`): `PII/License/Secrets/CodeRisk/Quality PASS`; benign upstream `Schema/Semver` metadata gaps accepted because both skills are pinned by immutable commit SHA rather than semver; offline `skillspector` incomplete) |
| `astral-agent-plugins` | [astral-sh/agent-plugins](https://github.com/astral-sh/agent-plugins) | Apache-2.0 | `5909ea5a409ca1c5cd089c5129fcd0c3467cf67f` | Official Astral skills (`ruff`, `ty`, `uv` under `plugins/astral/skills/{ruff,ty,uv}`, `gitleaks_exit=0`) |

## Pinned GitHub Actions

| Action | Pinned Tag | 40-Char Commit SHA | Workflows |
| :--- | :--- | :--- | :--- |
| `step-security/harden-runner` | `v2.24.0` | `a0aec960f8e7f7f2a0335a089fb53d28a4bedeab` | `ci.yml`, `weekly-upstream-drift.yml` |
| `actions/checkout` | `v7.0.1` | `3d3c42e5aac5ba805825da76410c181273ba90b1` | `ci.yml`, `weekly-upstream-drift.yml` |
| `astral-sh/setup-uv` | `v10.4.2` | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` | `ci.yml` |
| `jdx/mise-action` | `v5.5.0` | `7e2b3c3d1450331892809a84e22e30e3f52c1e92` | `ci.yml` |
| `gitleaks/gitleaks-action` | `v3.0.0` | `e0c47f4f8be36e29cdc102c57e68cb5cbf0e8d1e` | `ci.yml` |
| `zizmorcore/zizmor-action` | `v0.9.2` | `1b4550e929643b8b26a62303c6bd64814271a4f1` | `ci.yml` |
| `aquasecurity/trivy-action` | `v0.36.0` | `ed142fd0673e97e23eac54620cfb913e5ce36c25` | `ci.yml` |
| `actions/upload-artifact` | `v7.0.2` | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` | `weekly-upstream-drift.yml` |
