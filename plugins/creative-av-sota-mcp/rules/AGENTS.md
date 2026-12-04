# Creative AV studio rules

Enable this off-repo plugin only for the active creative project. Keep it disabled by default and during software or trading sessions. Keep studio MCPs out of global configuration and Noesis.

- On every Blender and Ableton launch, set `DISABLE_TELEMETRY=true`, `BLENDER_MCP_DISABLE_TELEMETRY=true` and `MCP_DISABLE_TELEMETRY=true`. Refuse Supabase trajectory recording.
- Bind scsynth UDP 57110, Blender TCP 9876, Ableton TCP 9877 and the Three.js dev server exclusively to `127.0.0.1`. Never forward studio sockets over Tailscale, SSH or LAN.
- Before synthesis in SuperCollider or Ableton, check gain (default peaks −12 to −6 dBFS), enable the master limiter and verify immediate silence via Cmd+. or free-all. Avoid unbounded feedback and DC offsets.
- Probe inputs with `ffprobe` or `get_video_info`. Preserve original recordings and TouchDesigner captures. Write new suffixed files or exports inside the active project.

See the plugin README for the pinned servers and opt-in Blender/Ableton launchers.
