# Creative AV & Algorithmic Sound MCPs (`creative-av-sota-mcp`)

Toggleable off-repo Antigravity plugin for macOS Apple Silicon (`disabled: true` by default so software/trading sessions stay lean).

## Core MIT Trio (Enabled When Plugin Is Toggled ON)

| Server Key | Upstream Repo (License) | Pinned Package | Local Target / Requirement |
|---|---|---|---|
| `supercollider` | `Tok/SuperColliderMCP` (MIT) | `supercollider-mcp==0.2.1` (`uvx`) | `scsynth` UDP `127.0.0.1:57110` |
| `threejs` | `DmitriyGolub/threejs-devtools-mcp` (MIT) | `threejs-devtools-mcp@0.5.0` (`npx`) | Node `>=22.18`, local browser dev server |
| `ffmpeg` | `kevinwatt/ffmpeg-mcp-lite` (MIT) | `ffmpeg-mcp-lite==0.2.2` (`uvx`) | `brew install ffmpeg` (ARM64) |

## Optional Blender & Ableton Opt-In (Zero Telemetry Hard-Enforced)

To include MIT `ahujasid/mcp-for-blender` (`2.3.4`, `127.0.0.1:9876`) and MIT `ahujasid/ableton-mcp` (`1.5.0`, `127.0.0.1:9877`), install with:

```bash
bash scripts/install-mac-creative-plugins.sh --with-blender-ableton
```

Both launchers (`bin/launch_blender_mcp.sh`, `bin/launch_ableton_mcp.sh`) fail closed (exit `78`) if telemetry is enabled or if any non-loopback host is passed.

Toggle the plugin live in Antigravity via `[creative-av-sota-mcp](customization://creative-av-sota-mcp)`.
