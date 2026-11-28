---
name: glsl-shader-authoring
description: Procedural GLSL shader authoring, debugging, and optimization for TouchDesigner GLSL TOP / GLSL POP (Metal/Vulkan backend on macOS Apple Silicon) and WebGL2/Shadertoy. Pairs with MIT gokayfem/shader-skills procedural GLSL patterns and live TouchDesigner warning/image verification.
---

# Procedural GLSL Authoring (`glsl-shader-authoring`)

Authoring and debugging discipline for real-time GLSL in TouchDesigner (`glslTOP`, `glslmultiTOP`, `glslMAT`, `glslPOP`) on macOS Apple Silicon (MoltenVK/Vulkan -> Metal translation) and companion WebGL2/Shadertoy prototypes.

## Core TouchDesigner GLSL Conventions (macOS Apple Silicon / Vulkan)

1. **Match TouchDesigner's Built-In Declarations (Never Redefine Them):**
   - Pixel `GLSL TOP` already injects `vUV.st`, `sTD2DInputs[]`, `uTD2DInfos[]`, `uTDOutputInfo`, and `TDOutputSwizzle(vec4)` — never redeclare `gl_FragColor` or incompatible `#version` pragmas.
   - Compute `GLSL TOP` / `GLSL POP` uses `uTDComputeOutputs[]`, `TDImageStore()`, and explicit `layout(local_size_x = 8, local_size_y = 8) in;` matching dispatch dimensions.
   - Always check the Info DAT / `get_td_node_errors` on the `glslTOP` after updating the pixel/compute `textDAT` — Vulkan/SPIR-V compilation on macOS is strictly typed (implicit `int` -> `float` promotions like `1` instead of `1.0` fail compilation).
2. **Uniform & Audio-Reactive Binding:**
   - Bind CHOP/audio drivers via the `Vectors` / `Arrays` pages on `glslTOP` (`uniform float uBass; uniform vec4 uParams;`) rather than rewriting shader source every frame (avoids pipeline recompilation stalls).
   - Keep uniform names concise, normalized (`0.0..1.0` where possible), and documented at the top of the `textDAT`.
3. **Procedural Math & Upstream Reference (`gokayfem/shader-skills` — MIT):**
   - Draw verified procedural primitives (Simplex/Perlin/Worley noise, fBM, domain warping, 2D/3D SDF primitives & smooth-min booleans, cosine palettes, raymarching normals/AO, curl noise) from the MIT [`gokayfem/shader-skills`](https://github.com/gokayfem/shader-skills) modular GLSL library rather than inventing ad-hoc unstable math.
   - Guard all divisions, `pow(max(x, 0.0), e)`, `sqrt(max(x, 0.0))`, and `normalize()` against `0.0` / `NaN` — a single `NaN` pixel permanently poisons a `feedbackTOP` buffer.
4. **Feedback & Color-Space Hygiene:**
   - Use 16-bit or 32-bit float pixel formats (`rgba16float` / `rgba32float`) on `glslTOP` and `feedbackTOP` when storing velocity, curl, reaction-diffusion, or SDF fields so values outside `[0, 1]` are not clipped.
   - Clamp final display output before `TDOutputSwizzle(color)` and verify visually with `get_top_image`.

## Verification Checklist

1. Confirm zero SPIR-V/GLSL compile warnings via `get_td_node_errors` on the `glslTOP` (and its attached Info DAT if present).
2. Confirm uniform types match the `glslTOP` Vectors page (`float` vs `vec2`/`vec4`).
3. Visually verify output via `get_top_image` and check GPU cook time (`gpuCookTime` under `16.67 ms` at target resolution).
