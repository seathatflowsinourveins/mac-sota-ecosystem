# Noesis remote bridge rules

- Keep this off-repo plugin opt-in and Mac domain-neutral for independent review. `MAC_BROKER_PORTS=0`: no Mac binds, forwarding or exposure of 4001, 4002, 7496, 7497, 8796, 8798 or CDP 9223. Live keys, execution MCPs and the broker/paper farm stay on Noesis.
- Protect the live primary `/mnt/z/noesis`. Write only in isolated worktrees under the executing WSL profile and project's configured base (honor explicit overrides). Land through a PR with governed squash/auto-merge. Detached `/tmp/tier0_*` audits are read-only.
- Dec 3, 2026: headless Noesis and Mac projects used `/mnt/z/workspaces`; the ext4 target was `workspaces` under the WSL user's home. Headless AGY and recent GUI Noesis/Mac children used `orca/workspaces` under that home. On Dec 3, two headless reads saw 0 bots and the GUI had 11 unpaused. Dec 4 confirmed 0 and 12 respectively. See the dispatch skill for profile defaults and nesting.
- Run heavy jobs via paired Orca, remote `systemd-run --user` or detached tmux so laptop sleep is harmless. Native pairing needs no SSH setup. Optional SSH/XERJ uses private Tailscale, verified host keys, key-only SSH :2222 and no agent forwarding. Use loopback portal tunnels; prohibit Funnel and wildcard binds.
- Probe within 1.5s. Offline, use Mac codebase-memory, XERJ and cached read-only manifests. Replay queued intents only with explicit `queue-flush --confirm`.
- Query remote XERJ only through the bridge. Keep memory databases on their own hosts. Exchange commits, PRs and immutable manifests.
