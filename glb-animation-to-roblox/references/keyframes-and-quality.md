# Keyframes, baking and quality

This reference explains the choices behind the CLI and how to decide what to keep, sample or simplify.

## 1. Kinds of keys

| Kind | What it is | Editability | Fidelity |
|---|---|---|---|
| Authored keys | Pose keys deliberately placed at chosen times | Best — few, meaningful keys | Exact by definition |
| Sampled / baked keys | A function or DCC evaluated at a fixed rate (e.g. 60 fps) | Dense; technically editable but tedious | Depends on sample rate; high rates approximate procedural motion well |
| Derived keys | A compact subset fitted to approximate a dense curve within a tolerance | Good | Controlled by the tolerance; can lose sharp details if relaxed too far |

**Baking** is just sampling before export. `GLTFExporter` and glTF do not bake by themselves: they write the times/values they receive. If a clip has 241 keys on all joints, the bake happened upstream (often a per-frame loop).

**Not every clip should be baked, and not every clip should be sparse.** Match the method to how the motion was made and how it will be edited.

## 2. What glTF/GLB stores

- `animations[].channels[]`: target `node` + `path` (`translation`, `rotation`, `scale`, `weights`).
- Each channel uses a sampler with `input` (key times in seconds, strictly increasing) and `output` (values). `interpolation` is `LINEAR`, `STEP` or `CUBICSPLINE`.
- `rotation` is a unit quaternion `[x,y,z,w]`; glTF specifies spherical linear interpolation for `LINEAR` rotations.
- `CUBICSPLINE` stores three values per key: in-tangent, value, out-tangent (tangents are per second). The CLI evaluates Hermite segments and converts them to sampled linear keys (default 60 fps; `--cubic-samples`).
- glTF has **no loop flag, priority, fade time, speed, or “in-place” flag**. Store intended playback metadata in a sidecar, guide, or game code.
- Nodes hold rest TRS. Animation channels hold the node's local TRS over time. When converting to Roblox curve keys, the useful quantity is the **delta relative to rest**:

```
restLocal      = compose(restTranslation, restRotation, restScale)
animatedLocal  = compose(T(t), R(t), S(t))
delta(t)       = inverse(restLocal) × animatedLocal(t)
keyRotation(t) = rotation part of delta(t)
keyPosition(t) = translation part of delta(t)
```

This works even when a joint's rest rotation is non-identity. It also explains why Root compensation (for example pinning a mouth to an anchor) must keep its translation keys intact.

## 3. Roblox curve semantics

- A `CurveAnimation` is applied as local offsets relative to the rig's rest pose; it is not a replacement rest pose.
- `Rotation` curves hold only rotation (CFrame rotation). `Position` curves hold local translation deltas.
- Roblox bones have no scale animation channel. Scale tracks are skipped with a warning by the CLI.
- Folders under `CurveAnimation` mirror joints. **Partial hierarchies** are allowed: a curve can include folders only from some sub-joint downward and only curves on joints it wants to own. That is why a clip that must leave head/root under another layer's control can simply omit curves for those joints.
- Playback settings (`Looped`, `Priority`, weight, fade) live on `AnimationTrack`/code, not in the animation data.

## 4. Looping vs non-looping

There is no universal endpoint rule:

- **Loop:** first and last sampled pose should match (translation + rotation) for every animated joint. If you also care about smoothness through the seam, match velocities (keep the same key spacing/trend at both ends or use cyclic fitting). Use `export-lua --loop` to check pose equality. `inspect` reports the endpoint difference for every clip regardless.
- **One-shot / transition:** endpoints can differ freely. A one-shot that should settle back to the base pose ends at that pose; a transition starts at pose A and ends at pose B.
- **Layered add-on:** keying only the affected joints and returning to rest/identity at the end lets the layer release control cleanly. This is an optional layering convention, not a requirement.
- **Held pose / cut:** endpoint equality is irrelevant; make sure the last key is at the intended time.

**Root motion:** keep root translation curves if gameplay consumes root motion or if the root moves around an anchor while a child stays pinned. Omit root curves (or filter them before building) for in-place clips. The CLI includes position curves whenever the joint's delta translation actually changes.

## 5. Sparse fitting (`--fit-angle`, `--fit-pos`)

By default the CLI writes every source key, so authored sparse keys remain sparse. For dense/procedural curves, optional fitting selects a subset of the existing keys with a top-down error check:

1. Start with the segment `[first, last]`; endpoints are always kept.
2. For every intermediate source key, compare the actual pose with linear/slerp interpolation between the segment endpoints.
3. Also test the midpoints between consecutive intermediate keys to reduce the chance of missing an error between samples.
4. If the worst error is within tolerance, accept the segment. Otherwise split at the worst source-key index and recurse.
5. Report actual maximum errors (measured at the same points) and key counts per joint.

Properties:
- Rotation error is measured as the quaternion angle between actual and interpolated rotation (degrees for `--fit-angle`).
- Translation error is Euclidean distance in model units (`--fit-pos`).
- Only original keys are selected (values are not resampled).
- `Constant` (STEP) curves are not fitted.
- It is still an approximation between tested points. For very fast or sharp motion, either lower the tolerance or keep that clip dense.

**Choosing tolerances** — start with something like `--fit-angle 0.25 --fit-pos 0.01`, read the report, and adjust:
- Lower is safer; raising it cuts keys.
- Key-frame count matters more for editability than raw error alone: e.g. a 60 fps 4 s wave at 181 keys may compress to 15–40 keys per joint at 0.25°.
- Preserve Root/anchor compensation translation with a tighter `--fit-pos` if a contact point must stay pinned.
- For a short whip/burst, reducing from 40 to 10 keys can soften the snap even if the sampled error looks modest — judge with your eyes or keep it dense.
- Compare against the dense source by playing both or sampling transforms/positions at the same times.

## 6. Baked assets and quality expectations

- Playback quality is not determined by “baked vs not baked” alone. A sparse curve with good interpolation can look identical; a dense curve can still look bad if sample rate is too low or rotation channels are wrong.
- Roblox interpolates linearly/slerp between Linear keys and Hermite between Cubic keys. Cubic tangents in Roblox are scalar tangents per component; glTF `CUBICSPLINE` tangents do not map one-to-one to editable Roblox tangents without extra work. Sampling cubic glTF channels and then either keeping dense linear keys or fitting linear sparse keys is predictable and easy to verify.
- Converting through multiple formats/importers can resample or reinterpret keys. Building the `CurveAnimation` directly from the GLB data avoids an opaque GLB → Roblox importer round-trip when key fidelity and editability matter.
- Quantisation in the generated Lua stores quaternions as signed 16-bit integers (`value / 32767`). Rotation error is below ~0.002° per component and negligible for normal animation.
