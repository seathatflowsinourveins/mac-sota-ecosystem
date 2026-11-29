---
name: noesis-orca-dispatch
description: >-
  Pair, dispatch, monitor, and coordinate heavy multi-runtime workflows (sim, backtest,
  ML, Optuna, Codex, Claude, OMP) from macOS onto the Noesis WSL2 workstation over
  Tailscale using Orca v1.4.281 remote orchestration, sleep-proof systemd-run/tmux jobs,
  Tailscale Serve HTTPS portals, SSH loopback tunnels, and offline queue fallback.
---

# Noesis Remote Orca & Job Dispatch

Use this skill on the Mac coordinator to assign, monitor, and supervise heavy workloads on the stationary `Noesis-SOTA` WSL2 workstation (`NOESIS_TAILSCALE_HOST`, e.g., `noesis.<tailnet>.ts.net`) without blocking local Mac work or losing jobs when the Mac sleeps.

## 1. Fast Reachability Check (Always First, `<=1.5s`)

Export your private tailnet FQDN once in your shell or `fnox` `noesis-remote` profile (`export NOESIS_TAILSCALE_HOST="noesis.<tailnet>.ts.net"`), then probe Noesis so a sleeping host fails fast instead of hanging:

```bash
scripts/noesis_dispatch.sh probe
```

- If `online: false`: do **not** retry in a loop. Inspect read-only cached manifests in `~/.cache/noesis-offline-mirror/`, continue local Mac work, or record the intent with `scripts/noesis_dispatch.sh queue-add ...` for later operator-confirmed replay.

## 2. Orca `v1.4.281` Remote Pairing & Multi-Runtime Orchestration

On Noesis WSL2 (`ADR-0034`), the headless server runs as a loopback-only `systemd --user` service (`orca-serve.service`, `--port 6768 --bind 127.0.0.1 --pairing-address "${NOESIS_TAILSCALE_HOST}:6768" --refuse-public`), exposed exclusively to the tailnet via Windows `tailscale serve --bg --tcp=6768 tcp://127.0.0.1:6768`.

### One-Time Pairing (Mac <-> Noesis)

1. On Noesis WSL2 (over SSH `ssh noesis`):
   ```bash
   ~/.local/bin/orca-ide pair --address "${NOESIS_TAILSCALE_HOST}:6768"
   ```
2. On Mac:
   ```bash
   orca environment add --name noesis --pairing-code "orca://pair?code=..." --json
   orca host list --json
   orca project setups --environment noesis --json
   ```

### Supervised Multi-Agent Orchestration (`--on noesis`)

Remember: `orca orchestration worker-start --on <server>` targets a **paired Orca server (`kind: environment`)**, never a bare SSH target. The coordinator Run lives on Mac while workers execute inside isolated Git worktrees on Noesis and survive Mac sleep:

```bash
# 1. Discover exact server-side repoId on Noesis
orca project setups --environment noesis --json

# 2. Create coordinator Run on Mac
orca orchestration run-create --environment local --name "noesis-heavy-study" --json

# 3. Write task brief to a file (never heredocs) and start supervised worker on Noesis
orca orchestration worker-start \
  --on noesis \
  --worktree new-top-level \
  --repo id:<noesisRepoId> \
  --name heavy-study-01 \
  --agent codex \
  --setup run \
  --spec-file /tmp/worker-brief.md \
  --json

# 4. Message a running worker on Noesis (replies return to Mac inbox)
orca orchestration send \
  --on noesis \
  --to dispatch:<dispatchId> \
  --type dispatch \
  --subject "Check validation gate" \
  --body-file /tmp/msg.md \
  --json

# 5. Read-only monitoring from Mac
orca worktree ps --environment noesis --json
orca agent list --environment noesis --json
orca orchestration worker-list --environment noesis --json
```

### Unsupervised Worktree Handoff on Noesis

```bash
orca worktree create \
  --environment noesis \
  --repo id:<noesisRepoId> \
  --name handoff-task \
  --no-parent \
  --agent claude \
  --prompt "<concise task brief>" \
  --json
```

## 3. Sleep-Proof Headless Job Runners (`systemd-run --user` & `tmux`)

Never execute write commands inside `/mnt/z/noesis`. Always isolate work into `/mnt/z/workspaces/<job-id>` (or read-only ephemeral `/tmp/tier0_*` worktrees):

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

# Secondary: detached re-attachable tmux session for interactive Codex / Claude / OMP runs
scripts/noesis_dispatch.sh tmux-job \
  --id multi-runtime-audit \
  --cmd "codex exec --sandbox read-only --ephemeral -c 'service_tier=\"default\"' -c 'features.fast_mode=false' 'Audit latest origin/main gates'"
ssh -t noesis 'tmux attach -t job-multi-runtime-audit'
```

## 4. Portal Federation, Wave 0/3A Observability & Loopback Tunnel Map

| Access Mode | Portals | URL / Command on Mac |
|---|---|---|
| **Tailscale Serve HTTPS (15 Portals)** *(direct browser/API)* | FINOS Workspace (`:1420`), OpenBB Unified API (`:6900`, `49/49` widgets / `8` tabs), Caddy Tearsheets/Allure (`:8793`), MLflow (`:5000`), Optuna (`:8080`), Dagster (`:3000`), Grafana + `tier0-loki` (`:3001`), Prometheus (`:9090`, 17 rules), Alertmanager (`:9093`), `ntfy` alert sink (`:8090`), Zensical (`:8010`), XERJ (`:9200`), Inspect (`:7575`), marimo (`:2718`), OmniRoute (`:20128`, ACL-locked) | `https://${NOESIS_TAILSCALE_HOST}:<port>/` |
| **SSH Loopback Tunnel (`noesis-portals`)** *(preserves strict loopback Origins & internal links)* | FINOS Workspace (`:1420`), FINOS API (`:8000`), OpenBB (`:6900`), DuckDB SQL UI (`:4213`), marimo Workbench (`:2718`) | `scripts/noesis_dispatch.sh portal-tunnel start` -> `http://127.0.0.1:<port>/` |
| **Internal Loopback Only on Noesis** *(never forwarded raw)* | `Loki` (`127.0.0.1:3100`, queried inside Grafana `:3001` via `tier0-loki`), `OTel Collector` (`:9464`/`:13133`), `Valkey` (`:6379`, `tier0:live:execution` Pub/Sub backing OpenBB live streams) | Inspect via Grafana `:3001` / OpenBB `:6900` |

Never open or forward broker ports (`4001`, `4002`, `7496`, `7497`, `8796`, `8798`) or CDP (`9223`) on Mac (`MAC_BROKER_PORTS=0`).

## 5. Bounded Offline Mirror & Operator-Confirmed Queue

```bash
# Refresh local read-only bounded mirror (<=10m manifests, <=25m tearsheets) while Noesis is online.
# Syncs native_dashboard_manifest.json (9/9 surfaces, 49/49 OpenBB widgets, zero_custom_html_js=true),
# h111/h112/h113_prewall_dossier.json, persymbol_e2e*.json, and HTML tearsheets:
scripts/noesis_dispatch.sh sync-mirror

# Queue a job while Noesis is offline (never auto-dispatches on reconnect)
scripts/noesis_dispatch.sh queue-add --id optuna-sweep --kind systemd --cmd "just reflect"
scripts/noesis_dispatch.sh queue-list

# Dry-run preview, then explicit operator-confirmed flush once Noesis is online
scripts/noesis_dispatch.sh queue-flush
scripts/noesis_dispatch.sh queue-flush --confirm
```
