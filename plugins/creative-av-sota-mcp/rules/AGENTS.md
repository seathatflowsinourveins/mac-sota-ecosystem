# Creative AV & Algorithmic Sound MCP Rules (`creative-av-sota-mcp`)

This toggleable off-repo Antigravity plugin (`disabled: true` by default) bundles MIT-licensed macOS creative coding MCP servers: `Tok/SuperColliderMCP` (`0.2.1`), `DmitriyGolub/threejs-devtools-mcp` (`0.5.0`), and `kevinwatt/ffmpeg-mcp-lite` (`0.2.2`), plus optional zero-telemetry launchers for `ahujasid/mcp-for-blender` (`2.3.4`) and `ahujasid/ableton-mcp` (`1.5.0`).

## Non-Negotiable Operating Rules

1. **Zero Telemetry Enforcement:** Keep `DISABLE_TELEMETRY=true`, `BLENDER_MCP_DISABLE_TELEMETRY=true`, and `MCP_DISABLE_TELEMETRY=true` active on every Blender and Ableton invocation. Never grant Supabase trajectory recording consent or disable telemetry blocks.
2. **Loopback-Only Security Boundary:** All local studio bridges (`scsynth` UDP `127.0.0.1:57110`, Blender TCP `127.0.0.1:9876`, Ableton TCP `127.0.0.1:9877`, Three.js dev server `127.0.0.1`) must stay strictly on loopback. Never bind to `0.0.0.0` or forward studio sockets over Tailscale, SSH tunnels, or LAN.
3. **Audio Output & Hearing Safety Limiter:** Before triggering real-time synthesis in SuperCollider or Ableton Live, verify gain levels are conservative (default peak `-12 dBFS` to `-6 dBFS`), keep the master safety limiter enabled, avoid unbounded feedback loops or DC offsets, and provide an immediate stop/silence path (`Cmd+.` / free-all).
4. **Non-Destructive Media Handling (`ffmpeg`):** Never overwrite original master recordings or TouchDesigner captures in place. Always probe input streams first (`get_video_info` / `ffprobe`), write transcoded outputs to a new suffixed path or dedicated `exports/` directory, and keep file operations inside the active creative project folder.
5. **Strict Off-Repo & Global Isolation:** Keep this plugin disabled when working on general software or Noesis trading sessions (`customization://creative-av-sota-mcp`). Never copy creative MCP entries into global `~/.gemini/config/mcp_config.json` or trading repos (`noesis`).
