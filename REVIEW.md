# Code Review Contract (`seathatflowsinourveins/mac-sota-ecosystem`)

Canonical fail-closed review standard for automated and opposite-family PR reviews (Claude Code `/code-review` & `/eval-builder`, Codex `codex review` / `codex exec`, and Gemini PR review). Every finding must cite an exact file path, line range, and reproducible verification command or counterexample.

## Severity & Merge Policy

- **P0 / P1 (Block Before Merge):** Any violation of Layer-A Mac neutrality, `MAC_BROKER_PORTS=0`, loopback-only OmniRoute `:20128` boundaries, banned-package/wrapper bypasses, ADR cap breaches, unsealed manifest drift, or secret exposure.
- **P2 (Fix or Explicitly Track):** Stale runtime version citations, missing bypass or non-false-positive regression tests, or narrow edge-case precision gaps.
- **Merge Strategy:** Merge via **`--squash --delete-branch`**; never bypass `prek` (`--no-verify`) or branch rulesets (`--admin`).

## Fail-Closed Review Invariants

### 1. Layer-A Mac Domain Neutrality & `MAC_BROKER_PORTS=0`
- Keep this repository strictly domain-neutral Layer-A Apple Silicon foundation: **`0` broker/domain bleed** in repo configs, templates, or user-scope registries, and **`MAC_BROKER_PORTS=0`**.
- Every local service listener (XERJ `:9200`, Ollama `:11434`, optional OmniRoute `:20128`) MUST bind strictly to loopback **`127.0.0.1`**; reject `0.0.0.0` or non-loopback binds and reject hardcoded home paths.

### 2. Loopback-Only OmniRoute `:20128` for Lane-2 `banked_api` Only
- Preserve Owner Rule #4 Mac loopback **`LOCAL_OMNIROUTE_URL`** (`http://127.0.0.1:20128`) strictly for **Lane-2 `banked_api` API-key-only workloads** (`combo_routing_permitted: false`, `OMNIROUTE_EMERGENCY_FALLBACK=false`, seamless `direct <-> omniroute-direct` switch via `scripts/model_router_probe.sh`).
- **Never ban `omniroute`** in `UPSTREAM_MAP.toml` `[rules].banned_packages`, and **never** auto-bootstrap `org.omniroute.local` as a standing LaunchAgent in `scripts/install-mac-foundation.sh` (inspect/retire legacy LaunchAgent only).
- **Lane-1 Interactive Consumer OAuth** stays 100% first-party native login across all interactive CLIs; consumer-OAuth proxying remains hard-banned.

### 3. `BMAD-METHOD` & Banned-Wrapper Enforcement (`scripts/verify_clean_install_layers.sh`)
- Enforce the `bmad-method` / `BMAD-METHOD` ban across `UPSTREAM_MAP.toml` (`[rules].banned_packages` and `[pins.*]`), `uv.lock` & `pyproject.toml` (PEP 503 normalized requirement-name extraction without echoing PEP 508 URL credentials), `mise.toml` & `core/mise.config.toml` (tool keys and values, catching `@bmad/*`), repo-root `npx` artifacts (case-insensitive prefix scan for `bmad`, `.bmad*`, `_bmad*`, `bmad-*`), `package.json` (symlink containment + `json.loads()` across dependency sections and `scripts`), and `scripts/install-mac-foundation.sh` (quote-aware comment-stripped `exec_lines` only).
- Preserve zero false positives on benign identifiers (`non-bmad-tools`) and policy comments.
- Continue rejecting retired `qmd` / `@tobilu/qmd` / `com.mac-sota.*`, excluded standalone peer pins (`oh-my-pi` / `omp`) in `UPSTREAM_MAP.toml` / installer, and banned wrapper daemons (`OMC`, `OMX`, `OMO`, `OpenClaw`).

### 4. Bounded `8/8` ADRs & Tamper-Evident Manifest Seal
- Strictly **`8/8`** ADRs under `docs/adr/` (`ADR-0001.md`..`ADR-0008.md`); **`0` `ADR-0009`**. Amend owning ADRs in place.
- Reseal `MAC_SOTA_CONVERGENCE_MANIFEST.json` via `uv run --no-sync python scripts/sync_mac_manifest.py --write` whenever any tracked input changes and verify `SYNC_MAC_MANIFEST_CHECK_OK=1`.

### 5. Owner Rule #4 Dual-Workhorse Routing, Pinned Tools & Zero-Secret Hygiene
- Primary dual workhorses: **`Gemini 4 Neon`** (`agy 1.5.30`, Mac template `core/runtime-configs/antigravity-cli-settings.json`) + **`GPT-6.3-Astra`** (`codex 0.177.3`, Standard service `model_reasoning_effort="high"`, `service_tier="default"`, `features.fast_mode=false`); Claude Code (`2.1.347`, `fastMode=false`) strictly capped at **`<= 50%`** of Fable/Max weekly budget. Preserve `Never restart` on live sessions.
- Keep `mise.toml` <-> `core/mise.config.toml` 1:1 identical (`AGY_CLI_DISABLE_AUTO_UPDATE="true"`), `pyproject.toml` `[tool.uv] exclude-newer = "7 days"`, `UPSTREAM_MAP.toml` parity (`check_upstream_drift.py --check-parity`), and 40-char SHA-pinned GitHub Actions.
- Never read, print, or commit raw secrets (`.env*`, `age.txt`, tokens, credentials, `config.json`); reject any `gitleaks` or `zizmor --pedantic` finding.

## Required Verification Gates Before Approval

```bash
uv run --no-sync python scripts/sync_mac_manifest.py --check
uv run --no-sync python scripts/check_upstream_drift.py --check-parity
/bin/bash scripts/verify_clean_install_layers.sh
/bin/bash scripts/doctor-mac-foundation.sh --json
uv run --no-sync ruff check . && uv run --no-sync ruff format --check .
shellcheck scripts/*.sh
actionlint
zizmor --strict-collection --offline --persona=pedantic .
gitleaks detect --no-git --source . --no-banner
uv run --no-sync pytest -q
```

- Expect **`0` pytest failures**, `SYNC_MAC_MANIFEST_CHECK_OK=1`, `CHECK_UPSTREAM_PARITY_OK=1`, `VERIFY_CLEAN_INSTALL_LAYERS_OK=1`, `doctor` **`verdict=PASS, fail_count=0`**, `actionlint RC=0`, `zizmor 0` findings, and `gitleaks 0` leaks.
