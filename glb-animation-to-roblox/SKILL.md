---
name: glb-animation-to-roblox
description: Only load when you need to bring glTF/GLB animations into Roblox Studio as editable keyframes.
---

# GLB Animations → Roblox Studio (editable keyframes)

This skill is a **toolkit, not a rigid contract**. Clip names, joint names, loop behavior, root motion, layering, interpolation and output layout are choices you make for the task. Only engine/format constraints are fixed. Everything below is optional technique you can combine as needed.

All supporting files live inside this skill directory:

- `scripts/glb_anim_to_roblox.py` — standalone Python 3 CLI (standard library only): inspect/prepare GLBs and generate Roblox `CurveAnimation` Luau.
- `references/keyframes-and-quality.md` — how keys, baking, sparse fitting and interpolation affect fidelity/editability.
- `references/roblox-import.md` — detailed Studio/Open Cloud pipeline, API shapes and pitfalls.
- `references/troubleshooting.md` — symptom → cause → fix table.

Read the reference that matches the task; you do not need all of them every time.

---

## What this skill lets you do

- Validate a GLB/glTF rig + clips (joints, channels, key counts, interpolation, loop-seam error, warnings).
- Produce a rig-only GLB for model upload (`strip-animations`), or repack JSON glTF into binary GLB (`gltf-to-glb`).
- Convert any clip from a GLB into a **native Roblox `CurveAnimation`** with real editable `RotationCurve` / `Vector3Curve` keys, then publish it as an Animation asset or leave it local.
- Keep authored sparse keys untouched, or reduce dense/baked curves to sparse editable keys with a measured error budget.
- Bring rig/static models into Studio and diagnose common import problems (missing textures, wrong structure, broken clip uploads).

---

## Choose the route

| Route | Good for | Things to know |
|---|---|---|
| Studio's native GLB importer / Animation Clip Editor (manual) | one-off, human-in-the-loop import | GUI workflow; docs do not promise key-for-key fidelity; glTF carries no Roblox loop flags/priorities; custom rigs can need manual tuning |
| Open Cloud upload of a clip GLB as `assetType: Animation` | not recommended as the primary route | upload can succeed, but on a custom bone rig the resulting asset played back wrongly (root track ignored, nested rest translations doubled) in testing; editability is not guaranteed |
| Parse GLB → build `CurveAnimation` in Studio → publish | default programmatic route; exact keys, editable curves, automation | requires Studio to create/publish the asset; this skill automates it |
| Build `KeyframeSequence` instead | tools/workflows that specifically expect pose-per-key data | valid alternative; `CurveAnimation` is the modern curve format and supports partial hierarchies naturally |

**Looping is a property of intent, not a requirement:**
- If a clip should loop, check that first and last poses match (and optionally that velocity is continuous) — `export-lua --loop` measures the seam.
- If it is one-shot, a transition, a hold, or anything else, endpoints may differ; do not force them equal.
- If a clip is a layered overlay, keying only the joints it should own is a useful pattern (partial hierarchy), and returning to identity at the end is useful when control is handed back — both optional.
- Root motion can be kept or removed depending on gameplay. In-place is not universal.
- Clip names are arbitrary. Use strings your game code or teammate expects, and keep them consistent across GLB, asset name and guide.

---

## Workflow A — prepare/export the GLB

1. **Rig sanity:** one skinned mesh per character is simplest (multiple skinned meshes are valid glTF but make a larger Roblox import). Unique joint/node names. Normalized skin weights, at most 4 influences per vertex. Clean bind pose. No constraints/IK in exported motion.
2. **Scale channels:** Roblox bone animation has no scale channel. Don't animate joint scale if the clip is Roblox-bound; this tool warns and skips scale channels.
3. **Key strategy** (pick per clip):
   - *Authored sparse keys*: key poses only at chosen times — best editability. Export them directly; do not bake them.
   - *Sampled/baked*: for procedural/DCC motion, sample at 30/60 fps or another rate as your quality target requires.
   - *Both*: keep a dense source and optionally fit sparse keys for the Roblox editable asset (see Workflow C and `references/keyframes-and-quality.md`).
4. **Interpolation:** `LINEAR`, `STEP` and `CUBICSPLINE` are read. `LINEAR`/`STEP` keep their key times; `CUBICSPLINE` is sampled to linear keys (default 60 fps, change with `--cubic-samples`).
5. **Export layout:** a rig-only model GLB + one-clip-per-GLB (or one multi-clip GLB) both work. Loop flags, priorities, hook anchors, intended layering, etc. are **not** stored by glTF — put them in a sidecar manifest, comments, or your game code.
6. **Inspect before import:**
   ```bash
   python scripts/glb_anim_to_roblox.py inspect path/to/model.glb
   ```
   It prints JSON with joints, skin attributes, images, and for every clip: channels, targets, key counts, interpolation, endpoint seam error, and warnings.
7. **Useful prep commands:**
   ```bash
   # rig-only GLB from a GLB that contains clips
   python scripts/glb_anim_to_roblox.py strip-animations in.glb rig_only.glb

   # JSON .gltf (data: URIs or local buffers/images) -> binary .glb
   python scripts/glb_anim_to_roblox.py gltf-to-glb in.gltf out.glb --strip-animations
   ```

---

## Workflow B — bring models into Roblox Studio

Typical automated route (details and API shapes in `references/roblox-import.md`):

1. Upload the rig-only GLB as a **Model** asset (`POST /assets/v1/assets`, multipart `request` + `fileContent`), poll the operation until done.
2. Insert into the place via `InsertService:LoadAsset(assetId, true)` in `execute_luau`, or the MCP `insert_asset` tool. Keep a staging folder in `ServerStorage`, clone for display copies, `PivotTo`/anchor as intended.
3. **Verify appearance**, not just texture properties. If a mesh renders grey/default while Studio logs `Failed to upload TexturePack ...` and the model uses `SurfaceAppearance` with a valid `ColorMap`:
   ```lua
   meshPart.TextureID = surfaceAppearance.ColorMap
   surfaceAppearance:Destroy()
   ```
   This switches that part to the direct texture path. Check both rig and static/cut models if both exist, and keep templates and placed copies consistent.
4. Check imported orientation and bounding boxes rather than assuming units/axes survived unchanged.

---

## Workflow C — native editable CurveAnimation assets

Use the CLI to generate a Luau script that builds the clip as a real `CurveAnimation` in Studio.

### Preserve keys (default)

```bash
python scripts/glb_anim_to_roblox.py export-lua clip.glb \
  --clip Walk --out walk.lua \
  --asset-name "Creature Walk" --group-id 123456789
```

- `--clip` takes a clip name or 0-based index; optional if the file contains one clip.
- `--asset-name` is arbitrary; defaults to the clip's own name.
- `--group-id` publishes under a group; `--user-id` under a user; omit both to publish under the logged-in Studio user.
- `--loop` verifies the endpoint seam and exits non-zero if it exceeds `--seam-angle` (default 0.05°) or `--seam-pos` (default 0.001). Omit `--loop` for one-shots/transitions; the report still shows the measured endpoint difference.
- `--no-publish --parent-path ServerStorage.SomeFolder` builds the `CurveAnimation` locally instead of publishing — useful for inspection or manual handling.
- `--report file.json` writes the JSON report separately; stdout also contains it.

### Optional sparse fit (when the source is dense)

```bash
python scripts/glb_anim_to_roblox.py export-lua walk.glb \
  --clip Walk --out walk_sparse.lua --asset-name "Creature Walk (editable)" \
  --group-id 123456789 --loop \
  --fit-angle 0.25 --fit-pos 0.01 --report walk_sparse.json
```

- **Without fit flags every source key is preserved** (authored sparse clips stay sparse).
- With `--fit-angle` / `--fit-pos`, keys are reduced per curve while keeping a measured error below the tolerance at source-key samples and interval midpoints. Endpoints are always kept. See `references/keyframes-and-quality.md` before choosing tolerances.
- `--resample FPS` forces a uniform dense grid instead (e.g. `--resample 60`).

### Run the generated Luau in Studio

The output is a self-contained Luau chunk using `CurveAnimation`, `RotationCurve`, `RotationCurveKey`, `Vector3Curve`, `FloatCurveKey`, `AssetService:CreatePlatformContentAsync` (or a local parent assignment). Run it through your Studio automation path: MCP `execute_luau` (`datamodel_type: "Edit"`), the Studio command bar, or a plugin.

For large scripts, don't inline them into the request body: serve the folder on localhost and fetch the text in Code Mode, e.g.
```bash
python -m http.server 8765 --bind 127.0.0.1 --directory path/to/folder
```
```js
const code = await (await fetch("http://127.0.0.1:8765/walk.lua")).text();
await tools.Roblox_Studio.execute_luau({ studio_id, datamodel_type: "Edit", code });
```

**What the generated script builds:**
- `CurveAnimation` named `--asset-name`.
- Folder hierarchy for the joints along every animated joint's ancestor path (no curves on the extra ancestor folders, so partial-hierarchy clips work).
- Per animated joint: `RotationCurve` named `Rotation` (quaternion `CFrame` keys) and/or `Vector3Curve` named `Position` (X/Y/Z `FloatCurve` keys) when that channel actually moves.
- Keys are **rest-relative deltas**: `delta(t) = inverse(restLocal) × animatedLocal(t)`, decomposed into rotation and translation. This matters when joints have non-identity rest rotations/offsets.
- On publish, returns JSON like `{"ok":true,"uri":"rbxassetid://123&version=1","name":"..."}`. Use the numeric asset ID in `Animation.AnimationId = "rbxassetid://123"`.

**Playback:** load the published animation on an `Animator` (under `AnimationController` for custom rigs, or `Humanoid` for characters) and call `Animator:LoadAnimation(animation)`. `Looped`, `Priority`, fades, speeds and overlay layering are set on the `AnimationTrack` / your gameplay code — not inside the GLB or curve asset.

---

## Quality and editability

**Sparse keys do not automatically lower quality, and baking is not automatically higher quality.** Quality depends on how well the keyed curves reproduce the intended motion:

- Fewer, well-placed keys with correct interpolation can match dense samples closely.
- Naive key dropping can soften fast transients, break anchor-preserving root compensation, open loop pops, or change quaternion paths.
- Keep a dense reference when fitting; start fairly tight (`0.25°` rotation, `0.01` position units are reasonable starting points, not rules), inspect the report's actual max errors and key counts, then relax only as far as the motion tolerates.
- For one-shots, do not require matching endpoints unless the motion should settle/return to a pose.
- For looped clips, verify the seam after any fitting.

More detail and formulas are in `references/keyframes-and-quality.md`.

---

## Conditional checks

Run only the checks that match the intended use:

- **Every clip:** finite values, expected duration, intended joints move, no unintended scale tracks, asset builds/loads.
- **Intended to loop:** first/last pose match (`--loop`), watch across the seam.
- **One-shot / overlay:** endpoints match the intended start/end poses (which may differ from each other); only intended joints are keyed for overlays.
- **Root-motion clip:** root translation curves survive; **in-place clip:** root does not drift.
- **Model:** textures visible (not just IDs present), orientation/scale/anchoring as intended.
- **Gameplay:** Animator plays the asset with intended `Looped`/`Priority` flags on a matching rig.

---

## Quick troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Grey model while `SurfaceAppearance.ColorMap` exists | PBR TexturePack upload failed → copy `ColorMap` to `MeshPart.TextureID`, remove `SurfaceAppearance` |
| `RotationCurve:SetKeys` → `Variant cast failed` | Studio build quirk with key arrays → insert `RotationCurveKey`s one by one via `InsertKey` (the generated Lua already does) |
| `.glb` file starts with `{` instead of `glTF` | it's JSON glTF; `gltf-to-glb` repacks it |
| Clip GLB uploaded as Animation plays wrong on custom rig | use native `CurveAnimation` route in Workflow C instead |
| Clips named differently across engine/GLB | pass `--clip` to pick by name or index; set `--asset-name` for the Roblox asset name |
| Dense 60 fps keys feel tedious to edit | try `--fit-angle` / `--fit-pos` and inspect the error report |
| Generated Lua too big for one command | fit sparse keys, split per clip, or serve the file locally and `fetch` it |

Full table: `references/troubleshooting.md`.
