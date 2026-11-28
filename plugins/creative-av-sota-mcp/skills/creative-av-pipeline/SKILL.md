---
name: creative-av-pipeline
description: Cross-tool macOS Apple Silicon audiovisual pipeline uniting SuperCollider OSC synthesis, Three.js WebGL/WebGPU r186 live inspection, FFmpeg media mastering, TouchDesigner OSC/TOP integration, and optional Blender/Ableton workflows. Use for algorithmic sound labs, generative web visuals, and AV capture pipelines.
---

# Creative AV & Algorithmic Sound Pipeline (`creative-av-pipeline`)

End-to-end macOS creative workflow across `creative-av-sota-mcp` (`supercollider`, `threejs`, `ffmpeg`, plus opt-in `blender`/`ableton`) paired cleanly with `touchdesigner-sota-mcp`.

## 1. Algorithmic Sound & OSC Sync (`supercollider` -> TouchDesigner)

1. **Local Synth Boot (`127.0.0.1:57110`):** Confirm SuperCollider `scsynth` is running locally on UDP `57110` before invoking `creative-av-sota-mcp_supercollider` (`Tok/SuperColliderMCP` `0.2.1`).
2. **Safe Gain Staging:** Start every test patch at conservative amplitude (`0.15`–`0.30`, keeping the built-in safety limiter active) and layer timestamped OSC bundles incrementally (pulse/clock -> bass/drone -> texture/percussion).
3. **TouchDesigner Reactive Bridge:**
   - Route audio into TouchDesigner via BlackHole/CoreAudio loopback (`audioDeviceInCHOP` -> `audioSpectrumCHOP` -> `analyzeCHOP` -> `lagCHOP` -> `nullCHOP`), OR send parameter telemetry over loopback OSC (`oscinCHOP` on a separate dedicated UDP port like `127.0.0.1:9000` so it never collides with `scsynth` `:57110`).
   - For browser-based WebAudio / Tone.js projects (e.g., `week11-sound-lab`), author clean TypeScript/JS WebAudio graphs directly in code (zero brittle custom WebAudio MCP shims) and validate rendered visuals/audio artifacts with `threejs` and `ffmpeg`.

## 2. Live WebGL / WebGPU Inspection (`threejs` + r186 Conventions)

1. Target modern **Three.js r186+** APIs (follow MIT `CloudAI-X/threejs-skills` conventions: `WebGPURenderer` + TSL or `WebGLRenderer`, `HDRLoader` instead of deprecated `RGBELoader`, `Timer` instead of `Clock`, `RenderPipeline` instead of `PostProcessing`, zero WebGL1 fallbacks).
2. Connect `creative-av-sota-mcp_threejs` (`threejs-devtools-mcp@0.5.0`) against the local Vite/dev server (`127.0.0.1`) to inspect scene graph hierarchy, material uniforms, GLSL/WGSL shader programs, draw calls, GPU memory, and live frame captures without mutating app source until verified.

## 3. Non-Destructive Media Mastering (`ffmpeg`)

1. Always inspect captures first (codec, pixel format, frame rate, sample rate, duration) before transcoding.
2. Recommended Apple Silicon / TouchDesigner export presets:
   - **Editorial / TD Playback Master:** ProRes 422 HQ or Hap (inside TouchDesigner `moviefileoutTOP`) with uncompressed PCM 48 kHz / 24-bit audio.
   - **Web / Preview Share:** H.264 (`libx264` or `h264_videotoolbox`, `-pix_fmt yuv420p`, `-movflags +faststart`) + AAC 48 kHz `256k`.
3. Always write outputs into a new filename or `exports/` directory; never clobber raw captures.

## 4. Optional Blender & Ableton Interop (Only When Opt-In Variant Active)

- **Blender -> TouchDesigner (`127.0.0.1:9876`, zero telemetry):** Export animated geometry/cameras via **USD** or **glTF/GLB** / **Alembic** and EXR environment maps, then ingest via `usdCOMP` / `alembicSOP` / `moviefileinTOP` in TouchDesigner.
- **Ableton Live -> TouchDesigner (`127.0.0.1:9877`, zero telemetry):** Sync transport/tempo via Ableton Link or TDAbleton; drive session clips via `creative-av-sota-mcp_ableton` strictly on loopback with `DISABLE_TELEMETRY=true`.
