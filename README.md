# Glb2Roblox

**Bring GLB/glTF animations into Roblox Studio as native, editable keyframes.**

Glb2Roblox packages [`glb-animation-to-roblox`](glb-animation-to-roblox/SKILL.md), a single agent skill plus a standalone Python CLI that turns glTF/GLB rigs and clips into native Roblox `CurveAnimation` assets. It keeps authored keys intact by default, can simplify dense clips to sparse editable keys with a measured error budget, and covers model prep, Studio import checks, publishing, and troubleshooting.

Works with **Claude Code**, **Codex CLI**, **OpenCode**, and **Gemini CLI**.

## Why it is better

- **Editable by design:** Builds native `CurveAnimation` instances with real `RotationCurve` and `Vector3Curve` keys, not opaque baked playback.
- **Keys first:** Keeps every source key by default. Optional sparse fitting only reduces dense clips within measured angle and position tolerances.
- **Zero Python dependencies:** The standalone CLI uses only the Python 3 standard library.
- **One toolkit:** Inspect rigs and clips, strip animations for model upload, repack JSON glTF into GLB, and generate Studio-ready Luau.
- **Studio-aware output:** Generates Luau that creates the curve hierarchy and publishes with `AssetService:CreatePlatformContentAsync`, or builds local instances for inspection.
- **Clear reports:** Surfaces channels, key counts, interpolation, loop seam error, warnings, fit error, and resulting key counts.
- **No forced conventions:** Loop flags, priorities, layering, root motion, clip names, and output layout stay explicit choices; only engine and glTF constraints are fixed.

## What it does

| CLI command | Purpose |
| --- | --- |
| `inspect FILE` | Summarizes skeletons, meshes, textures, and every clip: channels, targets, key counts, interpolation, endpoint seam error, and warnings. |
| `strip-animations IN OUT` | Copies a GLB or glTF without its animations, useful for a rig-only model upload from a GLB that contains clips. |
| `gltf-to-glb IN OUT [--strip-animations]` | Repacks a JSON glTF with data URIs or local buffers into one binary GLB. |
| `export-lua FILE --out OUT.lua [options]` | Generates self-contained Luau that builds a native Roblox `CurveAnimation` in Studio. Publishes by default; can stay local. |

The generated Luau:

- Creates a `CurveAnimation` named `--asset-name` with a folder hierarchy for the joints on each animated ancestor path.
- Adds `Rotation` curves (`RotationCurve` with quaternion `CFrame` keys) and `Position` curves (`Vector3Curve` with `X`, `Y`, `Z` `FloatCurve` keys) only when that channel actually moves.
- Stores keys as rest-relative deltas: `delta(t) = inverse(restLocal) * animatedLocal(t)`. This keeps clips correct when joints have non-identity rest rotations or offsets.
- Inserts rotation keys one at a time with `InsertKey`, avoiding the Studio `RotationCurve:SetKeys` quirk that can raise `Variant cast failed`.
- Publishes through `AssetService:CreatePlatformContentAsync` and reports JSON such as `{"ok":true,"uri":"rbxassetid://123&version=1","name":"..."}`, or parents the `CurveAnimation` under `--parent-path` when `--no-publish` is set.

## Requirements

- **Python 3** on `PATH`. No pip packages are needed.
- A **`.glb` or `.gltf`** file containing a skeleton and one or more animation clips.
- **Roblox Studio** to run the generated Luau through the Studio command bar, a plugin, or MCP `execute_luau` (`datamodel_type: "Edit"`).
- Studio login or group permissions if you publish assets as an Animation.

## Install

Glb2Roblox uses one canonical skill folder, [`glb-animation-to-roblox/`](glb-animation-to-roblox), plus optional command wrappers under [`integrations/`](integrations). Copy the entire skill folder, including `references/` and `scripts/`.

First get the repo:

```bash
git clone https://github.com/WitnessVisuals/Glb2Roblox.git
cd Glb2Roblox
```

The commands below use macOS/Linux/WSL syntax. On Windows PowerShell, use `Copy-Item -Recurse -Force` and `$HOME` instead of `cp -R` and `~`; for example:

```powershell
Copy-Item -Recurse -Force glb-animation-to-roblox "$HOME\.claude\skills\"
```

### Quick reference

| Harness | Global / project skill directory | Invoke manually |
| --- | --- | --- |
| Claude Code | `~/.claude/skills/` / `.claude/skills/` | `/glb-animation-to-roblox` |
| Codex CLI | `~/.agents/skills/` / `.agents/skills/` | `$glb-animation-to-roblox` or `/skills` picker |
| OpenCode | `~/.config/opencode/skills/` / `.opencode/skills/` | `@glb-animation-to-roblox`, or `/glb-animation-to-roblox` with the optional command |
| Gemini CLI | `~/.gemini/skills/` or `~/.agents/skills/`; project `.gemini/skills/` or `.agents/skills/` | `/glb-animation-to-roblox` with the optional command; otherwise consent-gated activation |

Models can also load the skill automatically when its description matches the task, except in Gemini CLI where activation still requires your approval.

### Claude Code

```bash
# All projects
mkdir -p ~/.claude/skills
cp -R glb-animation-to-roblox ~/.claude/skills/

# Or one project
mkdir -p .claude/skills
cp -R glb-animation-to-roblox .claude/skills/
```

- Invoke `/glb-animation-to-roblox`, or let Claude load the skill when the description matches.
- Personal skills live in `~/.claude/skills/`; project skills live in `.claude/skills/`.

### Codex CLI

```bash
# All projects
mkdir -p ~/.agents/skills
cp -R glb-animation-to-roblox ~/.agents/skills/

# Or one project
mkdir -p .agents/skills
cp -R glb-animation-to-roblox .agents/skills/
```

- Codex discovers repo skills under `.agents/skills/` from your working directory up to the repository root, and user skills under `~/.agents/skills/`. It does not use `~/.codex/skills`.
- Invoke explicitly with `$glb-animation-to-roblox` or pick it from `/skills`. Codex can also select it automatically based on the skill name.
- Codex CLI 0.176+ omits skill descriptions from the model's initial list by default. To show descriptions there, set `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`. Restart Codex if the skill does not appear.

### OpenCode

```bash
# All projects
mkdir -p ~/.config/opencode/skills
cp -R glb-animation-to-roblox ~/.config/opencode/skills/

# Optional: enables /glb-animation-to-roblox
mkdir -p ~/.config/opencode/commands
cp integrations/opencode/commands/glb-animation-to-roblox.md ~/.config/opencode/commands/

# Or one project
mkdir -p .opencode/skills .opencode/commands
cp -R glb-animation-to-roblox .opencode/skills/
cp integrations/opencode/commands/glb-animation-to-roblox.md .opencode/commands/
```

- Mention `@glb-animation-to-roblox` in a prompt to load it explicitly. With the optional command installed, `/glb-animation-to-roblox` also works.
- OpenCode advertises the skill's name, description, and ID to the model, which can load it with the `skill` tool when relevant.
- OpenCode also reads compatibility directories `.claude/skills/` and `.agents/skills/` (global and project), but `.opencode/skills/` or `~/.config/opencode/skills/` is the native location.

### Gemini CLI

```bash
# All projects
mkdir -p ~/.gemini/skills ~/.gemini/commands
cp -R glb-animation-to-roblox ~/.gemini/skills/
cp integrations/gemini/commands/glb-animation-to-roblox.toml ~/.gemini/commands/

# Or one project
mkdir -p .gemini/skills .gemini/commands
cp -R glb-animation-to-roblox .gemini/skills/
cp integrations/gemini/commands/glb-animation-to-roblox.toml .gemini/commands/
```

- Run `/skills reload` and `/skills list` to verify discovery, and `/commands reload` if the custom command does not appear. Use `/glb-animation-to-roblox` to invoke the skill through the optional command.
- Gemini CLI also supports `.agents/skills/` and `~/.agents/skills/` as aliases for `.gemini/skills/` and `~/.gemini/skills/`. Within the same tier, the `.agents` alias takes precedence. A single `~/.agents/skills/glb-animation-to-roblox/` copy serves both Codex and Gemini CLI.
- Gemini CLI shows the skill to the model, which may propose it, but activation always requires your approval through the `activate_skill` consent prompt.
- Gemini CLI's documentation now says unpaid and Google One users were moved to Antigravity CLI on June 18, 2026. These instructions apply to Gemini CLI where it is still available.

## Use it

Once the skill is installed, ask your agent to bring a GLB animation into Roblox Studio. The skill inspects the GLB, chooses the right route, generates the Luau, and helps run it in Studio.

For direct CLI use from the repo root:

```bash
# 1. Inspect rig, textures, clips, key counts, loop seam, warnings
python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py inspect path/to/model.glb

# 2. Prepare a rig-only model GLB for Studio upload
python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py strip-animations path/to/model.glb path/to/rig_only.glb

# 3. Generate Luau that builds and publishes one clip as a CurveAnimation
python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py export-lua path/to/clip.glb \
  --clip Walk --out walk.lua \
  --asset-name "Creature Walk" --group-id 123456789
```

On Windows, put each command on one line or use PowerShell backtick continuation.

Useful `export-lua` options:

- `--clip NAME_OR_INDEX`: pick a clip by name or 0-based index. Optional when the file has one clip.
- `--asset-name NAME`: set the Roblox asset and `CurveAnimation` name. Defaults to the clip name.
- `--group-id ID` / `--user-id ID`: publish under a group or user. Omit both to publish as the logged-in Studio user.
- `--no-publish --parent-path ServerStorage.SomeFolder`: build the `CurveAnimation` locally instead of publishing.
- `--loop`: verify that the first and last poses match within `--seam-angle` (default `0.05` degrees) and `--seam-pos` (default `0.001` model units). The command exits non-zero on a seam failure.
- `--fit-angle DEGREES` / `--fit-pos UNITS`: reduce dense/baked curves to sparse editable keys within a measured error budget. Endpoints are always kept.
- `--resample FPS`: force a uniform dense grid before building curves.
- `--cubic-samples FPS`: sampling rate used to linearize `CUBICSPLINE` channels (default `60`).
- `--report FILE.json`: write the JSON report to a file as well as stdout.

Example sparse fit for a looping walk:

```bash
python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py export-lua walk.glb \
  --clip Walk --out walk_sparse.lua --asset-name "Creature Walk (editable)" \
  --group-id 123456789 --loop \
  --fit-angle 0.25 --fit-pos 0.01 --report walk_sparse.json
```

Run the generated `.lua` in Studio through MCP `execute_luau` (`datamodel_type: "Edit"`), the Studio command bar, or a plugin. For large scripts, serve the folder on localhost and fetch the file text in Code Mode, or split the clips, or use sparse fitting to shrink the script.

Playback is controlled on an `Animator` at runtime:

```lua
local anim = Instance.new("Animation")
anim.AnimationId = "rbxassetid://123"
local track = animator:LoadAnimation(anim)
track.Looped = true
track.Priority = Enum.AnimationPriority.Action
track:Play(0)
```

`Looped`, `Priority`, fades, speed, and layering live on the `AnimationTrack` or in game code; glTF and Roblox animation data do not store them.

## Key behaviors and tips

- **Keep authored sparse keys:** By default every source key is preserved. Do not bake authored pose keys before exporting.
- **Dense clips:** Start sparse fitting around `--fit-angle 0.25 --fit-pos 0.01`, read the report's actual maximum errors and key counts, then relax only as far as the motion tolerates.
- **Loops are intent, not a rule:** Use `--loop` only for clips meant to loop. One-shots, transitions, holds, and overlays may have different first and last poses.
- **Layered clips:** Key only the joints the layer should own. Partial hierarchies and starting folders at a sub-joint are valid.
- **Root motion:** The CLI emits position curves whenever a joint's rest-relative translation changes. Keep root translation for root motion; omit or filter it for in-place clips.
- **Scale tracks:** Roblox bone animation has no scale channel. The CLI warns and skips scale channels.
- **Cubic glTF channels:** `CUBICSPLINE` channels are sampled to linear keys at 60 fps by default. Keeping linear keys or fitting them afterward is predictable and easy to verify.
- **Models and textures:** If a model renders grey while `SurfaceAppearance.ColorMap` is valid, set `MeshPart.TextureID = surfaceAppearance.ColorMap`, destroy the `SurfaceAppearance`, and verify visually on both templates and placed copies.
- **Model orientation:** Check imported orientation, scale, pivot, and bounding box in Studio. Use `PivotTo` and measure the bounding box instead of assuming units or axes survived.

More detail lives in the bundled references:

- [`references/keyframes-and-quality.md`](glb-animation-to-roblox/references/keyframes-and-quality.md): key kinds, glTF storage, delta math, sparse fitting, Roblox curve semantics.
- [`references/roblox-import.md`](glb-animation-to-roblox/references/roblox-import.md): Open Cloud model upload, Studio insertion, texture fallback, `CurveAnimation` publishing, playback.
- [`references/troubleshooting.md`](glb-animation-to-roblox/references/troubleshooting.md): symptom, cause, and fix table.

## Quick troubleshooting

| Symptom | Likely cause or fix |
| --- | --- |
| Grey or white model in Studio while `SurfaceAppearance.ColorMap` exists | PBR TexturePack upload failed. Copy `ColorMap` to `MeshPart.TextureID` and destroy the `SurfaceAppearance`. |
| Animation clip plays wrong after GLB upload as an Animation asset | Direct animation upload is unreliable on custom rigs. Use the `export-lua` native `CurveAnimation` route. |
| `.glb` file starts with `{` instead of `glTF` | It is JSON glTF. Repack it with `gltf-to-glb`. |
| `RotationCurve:SetKeys` raises `Variant cast failed` | Insert `RotationCurveKey` instances one by one with `InsertKey`. The generated Luau already does this. |
| Dense 60 fps keys feel tedious to edit | Generate a fitted version with `--fit-angle` and `--fit-pos`, then inspect the report. |
| Generated Lua is too large for one request | Fit sparse keys, split by clip, or serve the file on localhost and fetch it in Code Mode. |

## Repository layout

```text
Glb2Roblox/
├── README.md
├── LICENSE
├── glb-animation-to-roblox/
│   ├── SKILL.md
│   ├── references/
│   │   ├── keyframes-and-quality.md
│   │   ├── roblox-import.md
│   │   └── troubleshooting.md
│   └── scripts/
│       └── glb_anim_to_roblox.py
└── integrations/
    ├── opencode/
    │   └── commands/
    │       └── glb-animation-to-roblox.md
    └── gemini/
        └── commands/
            └── glb-animation-to-roblox.toml
```

## License

Glb2Roblox © 2026 Witness Visuals. Licensed under [Creative Commons Attribution 4.0 International](LICENSE) (CC BY 4.0).

When reusing or adapting Glb2Roblox, give appropriate credit to **Witness Visuals / Glb2Roblox**, link to the license, and indicate if changes were made.

---

Harness paths and invocation behavior were re-checked against the official Claude Code, Codex CLI, OpenCode, and Gemini CLI documentation on December 24, 2026.
