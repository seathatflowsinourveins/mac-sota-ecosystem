---
name: noesis-orca-dispatch
description: >-
  Pair, dispatch, monitor, and coordinate heavy multi-runtime workflows (sim, backtest,
  ML, Optuna, Codex, Claude, Pi) from macOS onto the Noesis WSL2 workstation over
  Tailscale using Orca (Mac v1.4.308 / paired WSL v1.4.304 / Win32 v1.4.295) remote orchestration, sleep-proof systemd-run/tmux jobs,
  Tailscale Serve HTTPS portals, SSH loopback tunnels, and offline queue fallback.
---

# Noesis Remote Orca & Job Dispatch

Use this skill on the Mac coordinator to assign, monitor, and supervise heavy workloads on the stationary `Noesis-SOTA` WSL2 workstation without blocking local Mac work or losing jobs when the Mac sleeps.

## 1. Fast Reachability Check (Paired Orca First; Optional SSH/Dispatch Probe `<=1.5s`)

- **Native Paired Orca (Zero SSH/Env Prerequisite on Mac):** Once `Noesis-WSL-SOTA` and `Mac-SOTA` are paired, `orca host list --json`, `orca orchestration worker-start --on Noesis-WSL-SOTA`, and `--on Mac-SOTA` work directly on Mac without requiring `NOESIS_TAILSCALE_HOST` or `~/.ssh/config.d/noesis` (`ssh noesis`).
- **Optional SSH / `noesis_dispatch.sh` / Remote XERJ Probe:** Only if you need `scripts/noesis_dispatch.sh` (`run-job`, `tmux-job`, `portal-tunnel`, `sync-mirror`) or the remote XERJ MCP, install `templates/ssh_config.noesis` -> `~/.ssh/config.d/noesis`, export your private tailnet FQDN once in your shell or `fnox` `noesis-remote` profile (`export NOESIS_TAILSCALE_HOST="noesis.<tailnet>.ts.net"`), and probe Noesis first so a sleeping host fails fast instead of hanging:

```bash
scripts/noesis_dispatch.sh probe
```

- If `online: false`: do **not** retry in a loop. Continue local Mac work, or record the intent with `scripts/noesis_dispatch.sh queue-add ...` for later operator-confirmed replay. Cached manifests in `~/.cache/noesis-offline-mirror/` are history, not a current publication: `mirror_receipt.json` then reports `online: false` with every cached member under `key_manifests_stale`. `last_verified_publication` names the producer generation and time of the last verified sync from this same source, if any. A sync from another source never inherits it.

## 2. Orca (`v1.4.308` Mac / `v1.4.304` Paired WSL / `v1.4.295` Win32) Bidirectional Remote Pairing, Bots & Phone Portable Control

Orca (Mac `darwin` upstream-stable `v1.4.308`, paired WSL `1.4.304`, Win32 compat pin `1.4.295`; `Mac-SOTA` observed live at `1.4.288` with its graph ready on `2026-12-04`; WSL headless cutover awaits owner verification as of `2026-12-04`) provides native E2EE v2 bidirectional control across **Mac**, **Noesis WSL2**, and **Phone** with zero custom proxies or tunnel wrappers.

### Distinct Host Naming Hygiene (Required Before Pairing)

Never leave two Orca profiles sharing the default `Noesis` hostname, or `--on-client` and mobile host switching become ambiguous:

| Orca Profile | Recommended `orca host name` | Role |
|---|---|---|
| Noesis WSL2 headless server (`~/.config/orca`, `:6768`) | `Noesis-WSL-SOTA` | Heavy compute, project-scoped worktrees, `--refuse-public` |
| Noesis WSL2 desktop GUI (`~/.config/orca-wsl-gui`) | `Noesis-WSL-GUI` | Bot host (`MASTER`, `FABLE`, `SENTINEL-REVIEW`) + primary Phone Relay & Push |
| MacBook Pro (`Mac-SOTA`, `:6768` opt-in) | `Mac-SOTA` | Portable coordinator + optional remote worker target (`--on Mac-SOTA`) |

> **Legacy Windows Orca `:6770` Transition:** All new pairings target WSL2 `Noesis-WSL-SOTA` (`:6768`) over Tailscale Serve TCP `:6768` (`ADR-0034`). Legacy Windows Orca `:6770` is being retired cleanly under Phase B with zero mobile interruption because the phone pairs directly to `Noesis-WSL-GUI` + delegates to `Noesis-WSL-SOTA`.

### Direction 1: `Mac -> Noesis-WSL-SOTA` (+ Bot Messaging)

On Noesis WSL2 (`ADR-0034`), the headless server runs as a loopback-only `systemd --user` service (`orca-serve.service`, `--supervise --no-pairing --port 6768 --bind 127.0.0.1 --pairing-address "${NOESIS_TAILSCALE_HOST}:6768" --refuse-public`), exposed exclusively to the tailnet via Windows `tailscale serve --bg --tcp=6768 tcp://127.0.0.1:6768`.

1. On Noesis WSL2 (directly on Noesis, or via optional `ssh noesis` if `~/.ssh/config.d/noesis` is configured — run interactively; **never** log or commit the printed pairing code):
   ```bash
   ~/.local/bin/orca-ide host name --environment local --name Noesis-WSL-SOTA
   ~/.local/bin/orca-ide pair --address "${NOESIS_TAILSCALE_HOST}:6768"
   ```
2. On Mac:
   ```bash
   orca environment add --name Noesis-WSL-SOTA --pairing-code "<PASTE_ORCA_PAIR_CODE>" --json
   orca host list --json
   orca worktree ps --environment Noesis-WSL-SOTA --json
   orca project setups --environment Noesis-WSL-SOTA --json
   ```

#### Supervised Multi-Agent Orchestration (`--on Noesis-WSL-SOTA`) & Bot Mail (`--on-client`)

Remember: `orca orchestration worker-start --on "<server>"` targets a **paired Orca server (`kind: environment`)**, never a bare SSH target. The coordinator Run lives on Mac while workers execute inside isolated Git worktrees on Noesis and survive Mac sleep:

```bash
# 1. Discover exact server-side repoId on Noesis-WSL-SOTA
orca project setups --environment Noesis-WSL-SOTA --json

# 2. Create coordinator Run on Mac
orca orchestration run-create --environment local --objective "noesis-heavy-study" --json

# 3. Write task brief to a file (never heredocs) and start supervised worker on Noesis
orca orchestration worker-start \
  --on Noesis-WSL-SOTA \
  --worktree new-top-level \
  --repo 'id:<noesisRepoId>' \
  --name heavy-study-01 \
  --agent codex \
  --setup run \
  --spec-file /tmp/worker-brief.md \
  --json

# 4a. Message a running worker owned by your Run (no --on; your Run routes dispatch:<id>)
orca orchestration send \
  --to "dispatch:<dispatchId>" \
  --type dispatch \
  --subject "Check validation gate" \
  --body-file /tmp/msg.md \
  --json

# 4b. Or mail a remote agent session on a paired server directly (--on + session/terminal handle)
orca orchestration send \
  --on Noesis-WSL-SOTA \
  --to "orca_session_id:<sessionId>" \
  --type question \
  --subject "Check validation gate" \
  --body-file /tmp/msg.md \
  --json

# 5. Message a bot (MASTER / FABLE / SENTINEL-REVIEW) on a paired desktop client
orca bot list
orca orchestration send \
  --on-client Noesis-WSL-GUI \
  --to "bot:<botId>" \
  --type question \
  --subject "Status check" \
  --body "Summarize active queue items" \
  --json

# 6. Read-only monitoring from Mac
orca worktree ps --environment Noesis-WSL-SOTA --json
orca agent list --environment Noesis-WSL-SOTA --json
orca orchestration worker-list --environment Noesis-WSL-SOTA --json
```

#### Unsupervised Worktree Handoff on Noesis

```bash
orca worktree create \
  --environment Noesis-WSL-SOTA \
  --repo 'id:<noesisRepoId>' \
  --name handoff-task \
  --no-parent \
  --agent claude \
  --prompt "<concise task brief>" \
  --json
```

### Direction 2: `Noesis-WSL-SOTA / MASTER -> Mac` (True Bidirectional Dispatch)

Enable Mac's native, hardened `launchd` Orca server so `Noesis-WSL-SOTA` or `MASTER` can dispatch supervised macOS/Apple Silicon tasks directly to Mac (`--on Mac-SOTA`):

1. On Mac (in a macOS GUI login session), inspect the hardened plan and install the 100% native LaunchAgent (`com.stablyai.orca.serve`) via `orca serve service install` **first** (so cold profiles start cleanly before renaming), then set the distinct local hostname via `orca host name --environment local --name Mac-SOTA`:
   ```bash
   # Auto-discovers Mac Tailscale IPv4 via `tailscale ip -4` or direct
   # `/Applications/Tailscale.app/Contents/MacOS/Tailscale ip -4` fallback
   # (never symlink the .app binary into ~/.local/bin/tailscale — crashes macOS Swift BundleIdentifiers.swift:49):
   export MAC_TAILSCALE_HOST="<mac>.<tailnet>.ts.net"     # from Tailscale status
   scripts/orca_mac_remote_serve.sh plan --dry-run
   scripts/orca_mac_remote_serve.sh install --pairing-address "${MAC_TAILSCALE_HOST}"
   ```
   - **Native LaunchAgent (`com.stablyai.orca.serve`) vs Orca Desktop Failover & Headless SSH (`orcad`):** Native `orca serve service install` writes the profile-scoped LaunchAgent `com.stablyai.orca.serve` under `gui/<uid>` (persisting `PATH` + `ORCA_USER_DATA_PATH`) and runs Electron with in-app updates. Local foundation/research/creative services remain strictly loopback-only (`127.0.0.1`, zero wildcard binds), while interactive Orca Desktop coordinates failover with persistent Tailscale-bound `com.stablyai.orca.serve` (`<MAC_TAILSCALE_IP>:6768`, `--refuse-public`) so remote dispatch stays reachable when Desktop is closed. Over headless SSH with nobody logged into the macOS desktop, do **not** run `serve service install`; instead generate/run the foreground Node runtime command via `scripts/orca_mac_remote_serve.sh headless-cmd --pairing-address "${MAC_TAILSCALE_HOST}"` (`env ORCA_SERVE_RUNTIME=orcad orca serve --supervise --no-pairing --port 6768 --bind ... --pairing-address ... --refuse-public`; no in-app updater).
   - Equivalent pure-CLI install without the helper (cold-start safe order + `--environment local` pinned):
     ```bash
     export MAC_TAILSCALE_IP="$(/Applications/Tailscale.app/Contents/MacOS/Tailscale ip -4)"  # or `tailscale ip -4` if CLI is on PATH
     orca serve service install --port 6768 --bind "${MAC_TAILSCALE_IP}" --pairing-address "${MAC_TAILSCALE_HOST}:6768" --refuse-public
     orca host name --environment local --name Mac-SOTA
     ```
   - **Desktop Control Least-Privilege:** `--grant-desktop-control` is rejected by both `orca serve service install` and `orca serve --no-pairing` and stays OFF by default; grant only interactively per paired client via `orca pair --address "${MAC_TAILSCALE_HOST}:6768" --grant-desktop-control` if explicitly needed.
2. On Mac (interactive — never log or commit the pairing code):
   ```bash
   orca pair --address "${MAC_TAILSCALE_HOST}:6768"
   ```
3. On Noesis WSL2 (`Noesis-WSL-SOTA` and/or `Noesis-WSL-GUI`), register `Mac-SOTA` and dispatch:
   ```bash
   ~/.local/bin/orca-ide environment add --name Mac-SOTA --pairing-code "<PASTE_ORCA_PAIR_CODE>" --json
   ~/.local/bin/orca-ide orchestration worker-start \
     --on Mac-SOTA \
     --worktree new-top-level \
     --repo 'id:<macRepoId>' \
     --name mac-native-check \
     --agent antigravity \
     --model gemini-4-neon-xhigh \
     --setup run \
     --spec-file /tmp/mac-task.md \
     --json
   ```

### Direction 3: Phone Portable Control (Zero-Interruption Relay + Push + Delegation)

Keep mobile access resilient anywhere (cellular, away-from-home Wi-Fi, and across Phase B retirement of Windows `:6770`):

- **Primary Path — Orca Cloud Mobile Relay (`mobile.desktop-relay.v1`, E2EE v2):** Sign each desktop/server into Orca Cloud (`orca auth status --json` -> `"state": "signed-in"`; note that Orca `1.4.308` rejects `--environment` on `orca auth status` because auth status is always local-host) and pair interactively with `orca pair --mobile --relay`. This unlocks `bots.mobile.v1` (`MASTER` / `FABLE` / `SENTINEL-REVIEW` chats & items) and `notifications.remote-push.v1` push alerts even when mobile Tailscale is off.
- **Delegated Multi-Host Control (`pairing.delegated-mobile-devices.v1`):** Pairing the phone to `Noesis-WSL-GUI` (which already holds saved environments `Noesis-WSL-SOTA` and `Mac-SOTA`) automatically delegates mobile control across all paired servers from one phone session without exposing public ports.
- **Optional Tailscale Direct Fallback:** Enabling Tailscale on iOS/Android allows direct WireGuard fallback to `<TAILSCALE_HOST>:6768` per `templates/tailnet_acl_snippet.hujson` (`tag:owner-mobile` -> `:6768` only; zero broker ports, zero Funnel).

## 3. Sleep-Proof Headless Job Runners (`systemd-run --user` & `tmux`)

Keep the selected primary immutable. The owner's WSL storage cutover designates `~/noesis` (the WSL account's ext4 home) as the operational checkout and `~/sota-data` as the operational data root; the helper defaults to them. Until Release Ops switches live services at the attended stop boundary, the pre-cutover 9p state on Disk-Z is held: `/mnt/z/noesis` and `/mnt/z/sota-data` stay live there and are then kept as cold backups. Run each job in its own worktree and land through a PR. Use detached `/tmp/tier0_*` only for read-only audits. Native Orca resolves the worktree base for the executing profile and selected project. The SSH helper uses `NOESIS_REPO_ROOT` to select the remote project. Select the remote profile with `NOESIS_ORCA_USER_DATA_PATH` when needed. On that profile, match the native `project setups` row by repository ID. Inherit `workspaceDir` when the project omits `worktreeBasePath`, and append the repo basename when `nestWorkspaces` is enabled. The helper reads only those two settings from the profile database in read-only mode. Supply `NOESIS_WORKSPACES_ROOT` to choose the final parent directory explicitly. Quote home-relative overrides on the Mac (for example, `NOESIS_WORKSPACES_ROOT='~/orca/workspaces'`) so the WSL account resolves them.

`run-job` and `tmux-job` resolve four operational paths on the WSL host before either launcher writes: the worktree base, the primary (`NOESIS_REPO_ROOT`, default `~/noesis`), the data root exported as `TIER0_DATA_ROOT` (`NOESIS_DATA_ROOT`, default `~/sota-data`) and the actual `jobs` log directory under `NOESIS_MANIFESTS_ROOT` (default `~/sota-data/manifests`). Each must be on native ext4. The helper resolves symlinks, reads the `findmnt` mount table and uses the longest matching mount, so it refuses a 9p/DrvFs path whether direct, symlinked, redirected through a subdirectory, bind-mounted or supplied as an override. It also refuses when the filesystem cannot be verified. Disk-Z holds only cold backups and dated observations, such as `/mnt/z/noesis` and legacy `/mnt/z/workspaces` trees. Paths under the declared cold roots (`NOESIS_COLD_ROOTS`, default `/mnt/z`) are refused in every launch role, including aliases, even when ext4 backs them or the volume is detached. The helper also reads each mount's device and `FSROOT` from `findmnt`, so a same-filesystem bind alias of a cold tree is refused, and a mount entry without that identity is refused as ambiguous. The helper never writes a worktree there and never moves or deletes those trees. Until a profile's base moves to ext4, pass an ext4 override such as `NOESIS_WORKSPACES_ROOT='~/workspaces'`.

On 2026-12-03 at 11:47–11:50 UTC, WSL MASTER observed headless 1.4.285 ready on `127.0.0.1:6768`. Two native reads saw zero reachable bots. GUI `:6771` returned 11 unpaused bots. The executing user was `sota` under `/home`.

| Profile and projects | Worktree base observed on WSL | Migration target |
|---|---|---|
| Headless noesis and mac-sota-ecosystem | `/mnt/z/workspaces` for all 53 non-main worktrees in the 30-day inventory | `workspaces` under the WSL user's home on ext4 |
| Headless agy-sota-convergence | Project override `orca/workspaces` under the WSL user's home | Keep the override |
| GUI noesis and mac-sota-ecosystem | Recent children under `orca/workspaces` in the GUI user's home | No migration recorded |

WSL MASTER rechecked both 1.4.285 profiles on 2026-12-04 at 03:10 UTC. All three setups were ready on each profile. Both used nested worktrees. The headless profile default and the three project overrides retained the bases above. All three GUI projects inherited its base. The reopened GUI returned 12 unpaused bots, including NOESIS-TV-META. The headless server again returned zero bots.

```bash
# Primary: cgroup-bounded systemd-run --user transient unit (survives SSH disconnect & Mac sleep)
scripts/noesis_dispatch.sh run-job \
  --id heavy-check-01 \
  --cmd "just check" \
  --memory-high 16G \
  --memory-max 24G \
  --cpu-quota 800%

# Inspect or stop from Mac
ssh noesis 'systemctl --user status tier0-job-heavy-check-01'
ssh noesis 'journalctl --user -u tier0-job-heavy-check-01 -f'

# Secondary: detached re-attachable tmux session for interactive Codex / Claude / Pi runs
scripts/noesis_dispatch.sh tmux-job \
  --id multi-runtime-audit \
  --cmd "codex exec --sandbox read-only --ephemeral -c 'service_tier=\"default\"' -c 'features.fast_mode=false' 'Audit latest origin/main gates'"
ssh -t noesis 'tmux attach -t job-multi-runtime-audit'
```

## 4. Portal Federation, Wave 0/3A Observability & Loopback Tunnel Map

| Access Mode | Portals | URL / Command on Mac |
|---|---|---|
| **Tailscale Serve HTTPS (14 Portals)** *(direct browser/API)* | FINOS Workspace (`:1420`), OpenBB Unified API (`:6900`, `52/52` widgets / `8` tabs per the documented cockpit snapshot), Caddy Tearsheets/Allure (`:8793`), MLflow (`:5000`), Optuna (`:8080`), Dagster (`:3000`), Grafana + `tier0-loki` (`:3001`), Prometheus (`:9090`, 17 rules), Alertmanager (`:9093`), `ntfy` alert sink (`:8090`), Zensical (`:8010`), XERJ (`:9200`), Inspect (`:7575`), marimo (`:2718`) *(the Mac OmniRoute binding is held under `ADR-0004`. On separately qualified hosts API-key-only `omniroute-direct` stays on loopback `:20128`, without forwarding, Tailscale exposure or consumer OAuth)* | `https://${NOESIS_TAILSCALE_HOST}:<port>/` |
| **SSH Loopback Tunnel (`noesis-portals`)** *(preserves strict loopback Origins & internal links)* | FINOS Workspace (`:1420`), FINOS API (`:8000`), OpenBB (`:6900`), DuckDB SQL UI (`:4213`), marimo Workbench (`:2718`) | `scripts/noesis_dispatch.sh portal-tunnel start` -> `http://127.0.0.1:<port>/` |
| **Internal Loopback Only on Noesis** *(never forwarded raw)* | `Loki` (`127.0.0.1:3100`, queried inside Grafana `:3001` via `tier0-loki`), `OTel Collector` (`:9464`/`:13133`), `Valkey` (`:6379`, `tier0:live:execution` Pub/Sub backing OpenBB live streams) | Inspect via Grafana `:3001` / OpenBB `:6900` |

Never open or forward broker ports (`4001`, `4002`, `7496`, `7497`, `8796`, `8798`) or CDP (`9223`) on Mac (`MAC_BROKER_PORTS=0`).

## 5. Bounded Offline Mirror & Operator-Confirmed Queue

```bash
# Refresh local read-only bounded mirror (<=10m manifests, <=25m tearsheets) while Noesis is online.
# Syncs native_dashboard_manifest.json (9/9 surfaces, 52/52 OpenBB widgets, zero_custom_html_js=true),
# h111/h112/h113_prewall_dossier.json, persymbol_e2e*.json, and HTML tearsheets:
scripts/noesis_dispatch.sh sync-mirror
# The default source is ~/sota-data/manifests on the WSL account.
# Success requires the producer's mirror_publication.json from this run: the contract source ID,
# a generation, a production time within 168 hours, and a SHA-256 and row count (0 allowed)
# for each of the six key manifests. Only valid JSON matching its attested digest is promoted.
# The v3 receipt lists current, missing, stale, invalid and unattested members and keeps the
# transfer time (synced_at_utc) apart from the producer time. Without producer evidence the run
# fails with attestation-missing. Every attempt, including offline and writer errors, replaces
# mirror_receipt.json with its effective result. last_verified_receipt keeps the six accepted
# member digests and row counts of the last verified run for the same endpoint and publisher
# across failures; only a new verified success replaces it. sync_and_doctor_launchd.sh exits 3 when an attempted mirror fails after a passing
# doctor; --require-mirror also runs the writer when offline and exits 3 without a verified sync.

# Queue a job while Noesis is offline (never auto-dispatches on reconnect)
scripts/noesis_dispatch.sh queue-add --id optuna-sweep --kind systemd --cmd "just reflect"
scripts/noesis_dispatch.sh queue-list

# Dry-run preview, then explicit operator-confirmed flush once Noesis is online
scripts/noesis_dispatch.sh queue-flush
scripts/noesis_dispatch.sh queue-flush --confirm
```
