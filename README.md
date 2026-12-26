<p align="center">
  <img src="assets/banner.png" alt="Glb2Roblox" width="801">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-CC%20BY%204.0-blue" alt="License: CC BY 4.0"></a>
  <a href="glb-animation-to-roblox/SKILL.md"><img src="https://img.shields.io/badge/Agent-Skill-E8657F" alt="Agent Skill"></a>
</p>

<p align="center">
  <a href="https://code.claude.com/docs/en/skills"><img src="https://img.shields.io/badge/Claude%20Code-D97757?logo=claude&logoColor=white" alt="Claude Code"></a>
  <a href="https://developers.openai.com/codex"><img src="https://img.shields.io/badge/Codex-10A37F?logo=gnometerminal&logoColor=white" alt="Codex"></a>
  <a href="https://opencode.ai"><img src="https://img.shields.io/badge/OpenCode-3B82F6?logo=opencode&logoColor=white" alt="OpenCode"></a>
  <a href="https://github.com/google-gemini/gemini-cli"><img src="https://img.shields.io/badge/Gemini%20CLI-4285F4?logo=googlegemini&logoColor=white" alt="Gemini CLI"></a>
</p>

<h3 align="center">GLB in → Inspect → Export Luau → Studio</h3>

<p align="center">
  Glb2Roblox is an agent skill and standalone Python CLI that brings GLB/glTF clips into<br>
  Roblox Studio as native, editable <code>CurveAnimation</code> keyframes.
</p>

<p align="center">
  <img src="assets/flow.webp" alt="Inspect, export, Studio" width="100%">
</p>

## Use it

Built for Roblox devs who use coding agents and want keys they can edit. Ask your agent to bring a GLB animation into Roblox Studio: it inspects the rig and clips, exports Luau, and publishes a native `CurveAnimation` with real `RotationCurve` and `Vector3Curve` tracks.

<p align="center">
  <img src="assets/scene.webp" alt="GLB clip opened, cut into editable keyframes, and staged into Roblox Studio" width="100%">
</p>

**Needs:** Python 3 on `PATH` (standard library only), a `.glb` or `.gltf` with a skeleton and clips, and Roblox Studio. Publishing uses your Studio login or group permissions.

| Command | What it does |
| --- | --- |
| `inspect FILE` | Reports the rig, meshes, textures, and every clip: channels, targets, keys, interpolation, loop seam, warnings. |
| `strip-animations IN OUT` | Copies a GLB/glTF without clips, ready for a rig-only model upload. |
| `gltf-to-glb IN OUT` | Repacks JSON glTF into one binary GLB. Add `--strip-animations` to drop clips. |
| `export-lua FILE --out OUT.lua` | Generates self-contained Luau that builds and publishes a native `CurveAnimation` in Studio. |

```bash
# from the repo root
python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py inspect walk.glb

python glb-animation-to-roblox/scripts/glb_anim_to_roblox.py export-lua walk.glb \
  --clip Walk --out walk.lua --asset-name "Creature Walk" --group-id 123456789
```

Run the `.lua` in Studio from the command bar, a plugin, or MCP `execute_luau` (`datamodel_type: "Edit"`). It publishes with `AssetService:CreatePlatformContentAsync` by default. Add `--no-publish --parent-path ServerStorage` to keep the `CurveAnimation` local instead. In game, load the asset with `Animator:LoadAnimation` and set `Looped` and `Priority` on the track yourself.

| `export-lua` flag | Effect |
| --- | --- |
| `--clip NAME_OR_INDEX` | Pick a clip by name or 0-based index. Optional for single-clip files. |
| `--asset-name NAME` | Name the asset and `CurveAnimation`. Defaults to the clip name. |
| `--group-id ID` / `--user-id ID` | Publish as a group or user. Omit both for the logged-in Studio user. |
| `--loop` | Require matching first and last poses (`--seam-angle` 0.05 degrees, `--seam-pos` 0.001 units). Fails on a mismatch. |
| `--fit-angle DEG` / `--fit-pos UNITS` | Fit sparse keys to dense curves within a measured error budget. Endpoints stay. |
| `--no-publish` | Build locally under `--parent-path` (default `ServerStorage`) instead of publishing. |
| `--report FILE.json` | Write the JSON report to a file too. |

### Good to know

- **Keys first.** Every source key is kept by default. Do not bake sparse clips before exporting.
- **Dense clips.** Start with `--fit-angle 0.25 --fit-pos 0.01`, read the report's real max error and key counts, then relax only as far as the motion allows.
- **Loops are intent.** Use `--loop` only on clips meant to loop. One-shots, transitions, and overlays may end on a different pose.
- **Root motion and scale.** Translation curves appear wherever a joint moves relative to rest: keep them for root motion, drop them for in-place clips. Scale tracks are skipped with a warning because Roblox bones cannot animate scale.
- **Studio quirks handled.** Keys are rest-relative deltas and rotation keys go in one at a time with `InsertKey`, so the `RotationCurve:SetKeys` `Variant cast failed` error never comes up.
- **Grey or misplaced models.** If `SurfaceAppearance.ColorMap` is valid but the mesh renders grey, copy it to `MeshPart.TextureID` and destroy the `SurfaceAppearance`. Measure imported orientation and scale with `PivotTo` and `GetBoundingBox()` instead of assuming they survived.

### References

- [`references/keyframes-and-quality.md`](glb-animation-to-roblox/references/keyframes-and-quality.md): key kinds, delta math, sparse fitting, curve semantics.
- [`references/roblox-import.md`](glb-animation-to-roblox/references/roblox-import.md): model upload, texture fallback, publishing, playback.
- [`references/troubleshooting.md`](glb-animation-to-roblox/references/troubleshooting.md): symptom, cause, fix.

## Install

```bash
git clone https://github.com/WitnessVisuals/Glb2Roblox.git
```

Copy the whole `glb-animation-to-roblox/` folder, including `references/` and `scripts/`, into your agent's skills folder.

| Agent | Global folder | Project folder | Invoke |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/skills/` | `.claude/skills/` | `/glb-animation-to-roblox` |
| Codex CLI | `~/.agents/skills/` | `.agents/skills/` | `$glb-animation-to-roblox` or `/skills` |
| OpenCode | `~/.config/opencode/skills/` | `.opencode/skills/` | `@glb-animation-to-roblox` |
| Gemini CLI | `~/.gemini/skills/` or `~/.agents/skills/` | `.gemini/skills/` or `.agents/skills/` | `/glb-animation-to-roblox` with command |

```bash
# global install, all projects (Claude Code shown)
mkdir -p ~/.claude/skills && cp -R Glb2Roblox/glb-animation-to-roblox ~/.claude/skills/

# project install, one repo (Claude Code shown)
mkdir -p .claude/skills && cp -R Glb2Roblox/glb-animation-to-roblox .claude/skills/
```

```powershell
Copy-Item -Recurse -Force .\Glb2Roblox\glb-animation-to-roblox "$HOME\.claude\skills\"
```

Optional slash commands for OpenCode and Gemini CLI live in [`integrations/`](integrations):

```bash
# OpenCode: global target shown, project target is .opencode/commands/
mkdir -p ~/.config/opencode/commands && cp Glb2Roblox/integrations/opencode/commands/glb-animation-to-roblox.md ~/.config/opencode/commands/

# Gemini CLI: global target shown, project target is .gemini/commands/
mkdir -p ~/.gemini/commands && cp Glb2Roblox/integrations/gemini/commands/glb-animation-to-roblox.toml ~/.gemini/commands/
```

- A single `~/.agents/skills/glb-animation-to-roblox/` copy serves both Codex and Gemini CLI. Gemini may propose the skill on its own, but activation always waits for your approval.
- Codex reads `~/.agents/skills/`, not `~/.codex/skills/`. Version 0.176+ hides skill descriptions from its list by default: invoke with `$glb-animation-to-roblox` or `/skills`, or set `omit_skill_descriptions = false` under `[features]` in `~/.codex/config.toml`.

## License

Glb2Roblox © 2026 Witness Visuals. Licensed under [Creative Commons Attribution 4.0 International](LICENSE) (CC BY 4.0).

Free to reuse with credit: give appropriate credit to **Witness Visuals / Glb2Roblox**, link the license, and indicate if changes were made.
