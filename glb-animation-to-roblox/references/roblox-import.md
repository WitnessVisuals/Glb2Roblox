# Roblox import reference

## 1. Models (rig / static)

### Upload a Model asset

Open Cloud Assets API (group or user creator):

```
POST https://apis.roblox.com/assets/v1/assets
Content-Type: multipart/form-data
  request = {"request":{
    "assetType":"Model",
    "displayName":"<name>",
    "description":"<optional>",
    "creationContext":{"creator":{"groupId":"<group id>"}}   // or {"userId":"<user id>"}
  }}
  fileContent = @model.glb ; type=model/gltf-binary
```

- `fileContent` may be `.glb`, `.gltf`, `.fbx`, `.rbxm`, `.rbxmx`. Prefer a single `.glb` with embedded textures.
- Response is an operation: poll `GET https://apis.roblox.com/assets/v1/operations/<operationId>` until `done: true`; read `response.assetId`, `response.moderationResult.moderationState`.
- Uploading a rig-only GLB produces a Model asset (usually a Package when `IsPackage` applies) that Studio can load.
- Open Cloud returns permanent assets; avoid re-uploading to “retry” a slow operation — poll it.

### Insert into the open place

- MCP tool: `insert_asset(assetId, parentPath, datamodel_type="Edit")`.
- Or in Luau: `game:GetService("InsertService"):LoadAsset(assetId, true)` returns a Model wrapper; rename/reparent it as needed.
- Inserted geometry often arrives with:
  - an extra Model/package wrapper (e.g. `Model -> Model -> MeshPart`),
  - `Anchored = false`, `CanCollide = true`,
  - an arbitrary pivot/yaw from the importer,
  - `PackageLink` children.

Typical staging steps:
```lua
for _, d in ipairs(model:GetDescendants()) do
    if d:IsA("PackageLink") then d:Destroy() end
    if d:IsA("BasePart") then d.Anchored = true; d.CanCollide = false end
end
model:PivotTo(CFrame.new(0, 0, 0))                 -- normalise axes
local boxCF, size = model:GetBoundingBox()
model:PivotTo(CFrame.new(targetCenter - boxCF.Position)) -- centre geometry, not pivot
```
`Model:PivotTo` acts on the model pivot, which is often offset from the geometry bounding box. Measure the box after normalising, then offset.

### Skinned rigs in Studio

- A single skinned GLB mesh usually imports as one `MeshPart` with `Bone` descendants (joint hierarchy) and an `AnimationController`. Multiple glTF primitives/meshes become multiple MeshParts; that still works but is heavier and more to manage.
- Bone rest transforms (`CFrame`) carry the bind pose. Do not edit them while authoring clips.
- When cloning rigs for display/gameplay, add an `Animator` under the `AnimationController` (or use an existing `Animator`) before loading animations.

### Textures that appear missing

Imported GLBs can attach textures in two ways:

1. `MeshPart.TextureID = "rbxassetid://..."`
2. A `SurfaceAppearance` child with `ColorMap` (and optionally other PBR maps).

If **all** of these are true:
- the mesh looks default grey/white in Edit/play,
- `MeshPart.TextureID` is empty (or unused),
- `SurfaceAppearance.ColorMap` is a non-empty `rbxassetid://...`,
- Studio output shows `Failed to upload TexturePack ... Referenced Asset ... is NOT found` / “PBR textures may not be visible”,

then Studio failed to build the PBR TexturePack for that part. Direct texture rendering still works:

```lua
for _, d in ipairs(model:GetDescendants()) do
    if d:IsA("MeshPart") then
        local sa = d:FindFirstChildWhichIsA("SurfaceAppearance")
        if sa and sa.ColorMap and sa.ColorMap ~= "" then
            d.TextureID = sa.ColorMap
            sa:Destroy()
        end
    end
end
```

This keeps base colour but drops extra PBR/emissive maps. Apply it consistently to templates and placed copies if you rebuild from templates. Verify by checking that every MeshPart has a non-empty `TextureID` and by looking at the viewport, not only by reading properties.

---

## 2. Animations

### Why not just upload the GLB as an Animation asset?

glTF stores node animation as keyed channels, but Roblox's direct animation-asset handling of an uploaded clip GLB is not a documented key-preserving transfer for arbitrary custom rigs:

- glTF does not carry Roblox loop flags or priorities.
- Studio's native GLB importer / Animation Clip Editor can import clips, but public docs do not guarantee unchanged key counts/times/interpolation, and custom rigs are the least predictable case.
- In testing, `POST /assets/v1/assets` with `assetType: "Animation"` and a clip GLB was accepted and approved, and the resulting asset loaded, **but on a custom bone rig the Root track did not apply and nested rest translations came out doubled**. Do not rely on this path for custom rigs without your own fixture test.

Building native Roblox animation data avoids these unknowns.

### CurveAnimation structure

`CurveAnimation` is a folder hierarchy mirroring rig joints. Under each joint folder:

- `Rotation` (`RotationCurve`): a list of `RotationCurveKey(time, CFrame, interpolation)`. Only the rotational part of the CFrame is used; position is ignored.
- `Position` (`Vector3Curve`): three `FloatCurve` children (`X`, `Y`, `Z`) with `FloatCurveKey(time, value, interpolation)`.
- `EulerRotationCurve` is an alternative rotation form (Euler angles, order-sensitive).

Example layout generated by this skill:

```
CurveAnimation "Walk"
├── Root            (Folder)
│   ├── Rotation    (RotationCurve)
│   ├── Position    (Vector3Curve: X, Y, Z FloatCurves)
│   └── Spine       (Folder)
│       ├── Rotation
│       └── ...
```

- Folder names must match joint (Bone) or Motor6D-target names on the rig.
- **Partial hierarchy matching:** not all joints need to be present. A clip can start folders at a sub-joint and omit curves for joints it should not override (useful for layered/overlay clips).
- Values are offsets relative to the model's rest pose, not absolute local transforms.
- `Easing`/interpolation per key: `Linear`, `Constant` (step), or `Cubic` with scalar `LeftTangent`/`RightTangent` (read tangent on the arriving key, right tangent on the outgoing key).
- Time values are seconds (arbitrary key times allowed; no forced 30 fps grid).

### Building via Luau

The generated script from `export-lua` uses the standard APIs. Key points if you adapt it:

```lua
local ca = Instance.new("CurveAnimation")
ca.Name = "My Animation"
-- create Folder / RotationCurve / Vector3Curve instances under ca ...

local rc = Instance.new("RotationCurve")
rc.Name = "Rotation"
rc.Parent = jointFolder

-- NOTE: On some Studio builds RotationCurve:SetKeys({RotationCurveKey...}) threw
-- "Variant cast failed". InsertKey works reliably:
for _, k in ipairs(keys) do
    rc:InsertKey(RotationCurveKey.new(t, CFrame.new(0,0,0, qx,qy,qz,qw), Enum.KeyInterpolationMode.Linear))
end

local vc = Instance.new("Vector3Curve")
vc.Name = "Position"
vc.Parent = jointFolder
vc:X():SetKeys(xKeys)   -- FloatCurve:SetKeys works
vc:Y():SetKeys(yKeys)
vc:Z():SetKeys(zKeys)
```

`CFrame.new(x, y, z, qx, qy, qz, qw)` constructs a CFrame from a quaternion; `CFrame.new(0, 0, 0, qx, qy, qz, qw)` is valid as a pure rotation.

### Publishing an Animation asset

For new code, Studio's `AssetService:CreatePlatformContentAsync` accepts any `AnimationClip` (including `CurveAnimation`) in Studio command bar / `execute_luau`:

```lua
local content, err = pcall(function()
    return AssetService:CreatePlatformContentAsync(ca, Enum.AssetType.Animation, {
        Name = "My Animation",
        Description = "...",
        CreatorType = Enum.AssetCreatorType.Group, -- optional; omit for logged-in user
        CreatorId = 123456789,                     -- required with Group
    })
end)
-- success: content.Uri == "rbxassetid://<assetId>&version=1"
```

- Omit `CreatorType`/`CreatorId` to publish under the current Studio user; pass Group + `CreatorId` for group-owned assets.
- `ca:Destroy()` after publishing if you only need the asset.
- Older API: `AssetService:CreateAssetAsync(ca, Enum.AssetType.Animation, {Name=..., Description=..., CreatorId=..., CreatorType=...})`; it may require a Studio beta feature depending on version.
- Updating an existing asset: `CreatePlatformContentAsync(ca, Enum.AssetType.Animation, { UpdateTarget = "rbxassetid://<id>" })`, or legacy `CreateAssetVersionAsync(ca, Enum.AssetType.Animation, assetId, {...})`.
- Local preview only: `AnimationClipProvider:RegisterAnimationClip(ca)` returns a temporary hash for the current Studio session; it does not mint a persistent asset ID.
- Open Cloud's Assets API accepts `.rbxm/.rbxmx` for Animation uploads, but Roblox warns files edited outside Studio may not upload/function. Creating the `CurveAnimation` in Studio and publishing via the API above avoids that.

### Local-only mode

`--no-publish --parent-path ServerStorage.SomeFolder` builds the `CurveAnimation` and leaves it parented in the DataModel. It is available for inspection, programmatic loading, or copying into a rig's animation-save container. A loose `CurveAnimation` in `ServerStorage` is not automatically registered with the Animation Editor; to edit in Studio's editor, use its own save/publish workflow or load the published asset into the editor. The keys are still real curves inside the instance.

### Running large generated scripts

Generated Luau for a dense clip can be tens or hundreds of KB. Ways to run it:

- Serve the folder with `python -m http.server` on loopback and `fetch` the file text in the agent's Code Mode `execute`, passing it as `code` to `execute_luau`.
- Split per clip.
- Fit sparse keys to shrink the script substantially.
- Paste into Studio's command bar for smaller scripts.

### Playback in game or preview

```lua
local animator = rig:FindFirstChildWhichIsA("AnimationController", true):FindFirstChildOfClass("Animator")
-- (create the Animator if missing)

local anim = Instance.new("Animation")
anim.AnimationId = "rbxassetid://<numericId>"   -- the &version=... suffix is not needed
local track = animator:LoadAnimation(anim)
track.Looped = true                              -- set according to intended playback, not asset data
track.Priority = Enum.AnimationPriority.Action   -- Movement / Action / Action2 etc. as needed
track:Play(0)
```

- `Animator` must be in the DataModel (Workspace) for `LoadAnimation`.
- On custom rigs, `AnimationController` + `Animator` works; humanoid characters use the Humanoid's `Animator`.
- Loop flags/priorities can be set on the track at runtime or in Studio on saved tracks. Priorities matter when layering multiple tracks: a higher-priority track overrides the joints it keys while lower-priority tracks keep animating unkeyed joints.
- For overlaps/preview grids, several copies of a rig can each run their own track.

### Asset versioning / group ownership

- Published animation assets are owned by the group or user passed to `CreatePlatformContentAsync` (or the logged-in user by default).
- An animation asset created under a group can be used by experiences owned by that group. For user-owned experiences, publish under that user.
- Asset IDs created by Open Cloud model uploads inside the package may belong to the same creator; check permissions if the experience cannot use an asset.

---

## 3. Limits and good hygiene

- Up to 4 bone influences per vertex (glTF `JOINTS_0`/`WEIGHTS_0`), weights normalized.
- Keep joint names unique; avoid a joint sharing a name with the mesh node.
- Rig at identity, Scale 1 during authoring/export; avoid non-unit model scale before animation export.
- No morph targets or joint scale animation in the native curve path.
- Very large generated scripts may need splitting or fitting; check Studio command/MCP payload limits.
- Save the place (`save_place`) after changes that should persist; edits during playtests are not written back to Edit.
