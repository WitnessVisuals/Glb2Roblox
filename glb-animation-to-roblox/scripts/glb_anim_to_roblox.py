#!/usr/bin/env python3
"""
glb_anim_to_roblox.py - standalone helper for turning glTF/GLB skeletons + clips into
native, editable Roblox Studio CurveAnimation assets (and for preparing model GLBs).

Pure Python 3 standard library (no numpy, no third-party packages).

Subcommands
-----------
  inspect FILE [--json]
      Summarise skeletons, meshes/textures and every animation clip: channels, key
      counts, interpolation, loop-seam error, warnings (scale tracks, non-joint
      targets, etc.). Accepts .glb, embedded .gltf JSON, or .gltf + local buffers.

  strip-animations IN OUT
      Copy a GLB (or glTF) without its animations - handy for producing a rig-only
      model upload from a GLB that contains clips.

  gltf-to-glb IN OUT [--strip-animations]
      Repack a JSON glTF (data: URIs or local files) into a single binary .glb.

  export-lua FILE --out OUT.lua [options]
      Build a Luau script that creates a native Roblox CurveAnimation in Studio and
      either publishes it as an Animation asset (default) or leaves it as a local
      CurveAnimation instance (--no-publish).
      - Keys are rest-relative deltas: delta(t) = inverse(restLocal) * animatedLocal.
      - By default every source key is preserved. Use --fit-angle / --fit-pos to
        simplify dense/baked curves to sparse editable keys with a measured error
        bound (see --report). Endpoints and extrema are preserved.
      - --loop checks the loop seam; without --loop a clip may start and end on
        different poses (one-shots, transitions, holds, etc. are all fine).
      - Scale channels are not representable as Roblox bone animation and are
        skipped with a warning.
      - --clip accepts a clip name or 0-based index; if omitted and the file has
        one clip, that clip is used.

The generated Luau uses only standard Roblox APIs and can be run from the Studio
command bar, a plugin, or an MCP execute_luau call. For large scripts, serve the
file locally and fetch its text in the executing agent.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import json
import math
import pathlib
import struct
import sys

# --------------------------------------------------------------------------------------
# GLB / glTF reading and writing
# --------------------------------------------------------------------------------------

COMPONENT_TYPES = {
    5120: ("b", 1, 127.0),
    5121: ("B", 1, 255.0),
    5122: ("h", 2, 32767.0),
    5123: ("H", 2, 65535.0),
    5125: ("I", 4, 4294967295.0),
    5126: ("f", 4, 1.0),
}
TYPE_COUNTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


class GlbError(Exception):
    pass


def _decode_uri(uri: str, base_dir: pathlib.Path | None) -> bytes:
    if uri.startswith("data:"):
        head, _, payload = uri.partition(",")
        if ";base64" in head:
            return base64.b64decode(payload)
        from urllib.parse import unquote_to_bytes
        return unquote_to_bytes(payload)
    if base_dir is None:
        raise GlbError("external URI in GLB is not supported: " + uri[:60])
    from urllib.parse import unquote
    return (base_dir / unquote(uri)).read_bytes()


def _normalize_json_gltf(j: dict, base_dir: pathlib.Path | None) -> tuple[dict, bytes]:
    """Move data-URI/external buffers and images into one binary blob + bufferViews."""
    j = json.loads(json.dumps(j))  # shallow-ish deep copy
    blob = bytearray()
    offsets = []
    for b in j.get("buffers", []):
        offsets.append(len(blob))
        if "uri" in b:
            data = _decode_uri(b["uri"], base_dir)
        else:
            data = b""
        blob += data
        while len(blob) % 4:
            blob += b"\x00"
    for bv in j.get("bufferViews", []):
        bi = bv.get("buffer", 0)
        bv["byteOffset"] = bv.get("byteOffset", 0) + (offsets[bi] if bi < len(offsets) else 0)
        bv.pop("buffer", None)
    for im in j.get("images", []):
        if "uri" in im:
            data = _decode_uri(im["uri"], base_dir)
            while len(blob) % 4:
                blob += b"\x00"
            off = len(blob)
            blob += data
            while len(blob) % 4:
                blob += b"\x00"
            im.pop("uri", None)
            im["bufferView"] = len(j.setdefault("bufferViews", []))
            j["bufferViews"].append({"byteOffset": off, "byteLength": len(data)})
    j.pop("buffers", None)
    j.pop("buffers", None)
    return j, bytes(blob)


def load_gltf(path: str | pathlib.Path) -> tuple[dict, bytes, bool]:
    """Return (json, bin, was_binary). Supports .glb, embedded JSON glTF, and .gltf+files."""
    p = pathlib.Path(path)
    data = p.read_bytes()
    if len(data) >= 4 and data[:4] == b"glTF":
        if len(data) < 12:
            raise GlbError("truncated GLB header")
        magic, version, length = struct.unpack_from("<III", data, 0)
        if version != 2:
            raise GlbError(f"unsupported GLB version {version}")
        if length > len(data):
            raise GlbError(f"GLB declares {length} bytes but file has {len(data)}")
        off = 12
        j = None
        bin_ = b""
        while off + 8 <= length:
            clen, ctype = struct.unpack_from("<II", data, off)
            cdata = data[off + 8: off + 8 + clen]
            off += 8 + clen
            if ctype == 0x4E4F534A:
                j = json.loads(cdata.decode("utf-8").rstrip(" \t\r\n\x00"))
            elif ctype == 0x004E4942 and not bin_:
                bin_ = cdata
        if j is None:
            raise GlbError("GLB has no JSON chunk")
        return j, bin_, True
    # JSON glTF (possibly misnamed .glb)
    try:
        j = json.loads(data.decode("utf-8-sig").rstrip("\x00"))
    except Exception as e:
        raise GlbError(f"not a GLB/glTF file: {p} ({e})")
    j2, bin_ = _normalize_json_gltf(j, p.parent)
    return j2, bin_, False


def write_glb(j: dict, bin_: bytes, out_path: str | pathlib.Path) -> int:
    j = json.loads(json.dumps(j))
    j["asset"] = dict(j.get("asset", {}))
    j["asset"].setdefault("version", "2.0")
    for bv in j.get("bufferViews", []):
        bv.pop("buffer", None)
    if bin_:
        j["buffers"] = [{"byteLength": len(bin_)}]
    else:
        j.pop("buffers", None)
    for im in j.get("images", []):
        if "uri" in im and str(im["uri"]).startswith("data:"):
            raise GlbError("internal: data URI image left in normalized JSON")
    jb = json.dumps(j, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    jb += b" " * ((4 - len(jb) % 4) % 4)
    bb = bytes(bin_) + b"\x00" * ((4 - len(bin_) % 4) % 4) if bin_ else b""
    total = 12 + 8 + len(jb) + ((8 + len(bb)) if bb else 0)
    out = bytearray(struct.pack("<III", 0x46546C67, 2, total))
    out += struct.pack("<II", len(jb), 0x4E4F534A) + jb
    if bb:
        out += struct.pack("<II", len(bb), 0x004E4942) + bb
    pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(out_path).write_bytes(bytes(out))
    return len(out)


def read_accessor(j: dict, bin_: bytes, idx: int) -> list:
    a = j["accessors"][idx]
    if "bufferView" not in a:
        # sparse-only / zero-filled accessor
        ncomp = TYPE_COUNTS[a["type"]]
        return [tuple([0.0] * ncomp) if ncomp > 1 else 0.0 for _ in range(a["count"])]
    bv = j["bufferViews"][a["bufferView"]]
    fmt, csize, norm = COMPONENT_TYPES[a["componentType"]]
    ncomp = TYPE_COUNTS[a["type"]]
    count = a["count"]
    stride = bv.get("byteStride") or (csize * ncomp)
    start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    vals = []
    if stride == csize * ncomp:
        flat = struct.unpack_from("<" + fmt * (count * ncomp), bin_, start)
        rows = [flat[i * ncomp:(i + 1) * ncomp] for i in range(count)]
    else:
        rows = [struct.unpack_from("<" + fmt * ncomp, bin_, start + i * stride) for i in range(count)]
    if a.get("normalized") and a["componentType"] != 5126:
        mx = COMPONENT_TYPES[a["componentType"]][2]
        rows = [tuple(max(-1.0, v / mx) for v in row) for row in rows]
    if ncomp == 1:
        return [row[0] for row in rows]
    return [tuple(float(v) for v in row) for row in rows]


# --------------------------------------------------------------------------------------
# Small math helpers (row-major 3x3 and 4x4 matrices)
# --------------------------------------------------------------------------------------

def mat_mul(a, b):
    n, m, p = len(a), len(b), len(b[0])
    return [[sum(a[i][k] * b[k][j] for k in range(m)) for j in range(p)] for i in range(n)]


def mat_inv_rigid(m):
    """Inverse of a 4x4 affine matrix (general 3x3 inverse via adjugate)."""
    r = [row[:3] for row in m[:3]]
    det = (r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1])
           - r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0])
           + r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0]))
    if abs(det) < 1e-12:
        ri = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    else:
        invd = 1.0 / det
        ri = [
            [(r[1][1] * r[2][2] - r[1][2] * r[2][1]) * invd, (r[0][2] * r[2][1] - r[0][1] * r[2][2]) * invd, (r[0][1] * r[1][2] - r[0][2] * r[1][1]) * invd],
            [(r[1][2] * r[2][0] - r[1][0] * r[2][2]) * invd, (r[0][0] * r[2][2] - r[0][2] * r[2][0]) * invd, (r[0][2] * r[1][0] - r[0][0] * r[1][2]) * invd],
            [(r[1][0] * r[2][1] - r[1][1] * r[2][0]) * invd, (r[0][1] * r[2][0] - r[0][0] * r[2][1]) * invd, (r[0][0] * r[1][1] - r[0][1] * r[1][0]) * invd],
        ]
    t = [m[0][3], m[1][3], m[2][3]]
    ti = [-sum(ri[i][k] * t[k] for k in range(3)) for i in range(3)]
    return [[ri[0][0], ri[0][1], ri[0][2], ti[0]], [ri[1][0], ri[1][1], ri[1][2], ti[1]], [ri[2][0], ri[2][1], ri[2][2], ti[2]], [0.0, 0.0, 0.0, 1.0]]


def quat_norm(q):
    n = math.sqrt(sum(v * v for v in q))
    if n < 1e-15:
        return (0.0, 0.0, 0.0, 1.0)
    return tuple(v / n for v in q)


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def quat_conj(q):
    return (-q[0], -q[1], -q[2], q[3])


def quat_dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def quat_angle(a, b):
    """Angle in radians between two rotations."""
    d = min(1.0, abs(quat_dot(quat_norm(a), quat_norm(b))))
    return 2.0 * math.acos(d)


def quat_slerp(a, b, u):
    a = quat_norm(a); b = quat_norm(b)
    d = quat_dot(a, b)
    if d < 0:
        b = tuple(-v for v in b); d = -d
    if d > 0.9995:
        return quat_norm(tuple(a[i] + (b[i] - a[i]) * u for i in range(4)))
    th0 = math.acos(min(1.0, d)); th = th0 * u
    s0 = math.sin(th0 - th) / math.sin(th0); s1 = math.sin(th) / math.sin(th0)
    return tuple(a[i] * s0 + b[i] * s1 for i in range(4))


def compose_matrix(t, q, s):
    x, y, z, w = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    r = [
        [1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy)],
        [2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx)],
        [2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy)],
    ]
    m = [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)]
    m.append([0.0, 0.0, 0.0, 1.0])
    return m


def mat_to_quat(m):
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        w = 0.25 * s; x = (m[2][1] - m[1][2]) / s; y = (m[0][2] - m[2][0]) / s; z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(max(1e-20, 1.0 + m[0][0] - m[1][1] - m[2][2])) * 2
        w = (m[2][1] - m[1][2]) / s; x = 0.25 * s; y = (m[0][1] + m[1][0]) / s; z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(max(1e-20, 1.0 + m[1][1] - m[0][0] - m[2][2])) * 2
        w = (m[0][2] - m[2][0]) / s; x = (m[0][1] + m[1][0]) / s; y = 0.25 * s; z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(max(1e-20, 1.0 + m[2][2] - m[0][0] - m[1][1])) * 2
        w = (m[1][0] - m[0][1]) / s; x = (m[0][2] + m[2][0]) / s; y = (m[1][2] + m[2][1]) / s; z = 0.25 * s
    q = quat_norm((x, y, z, w))
    return (0.0, 0.0, 0.0, 1.0) if not all(math.isfinite(v) for v in q) else q


def node_rest(node: dict):
    t = tuple(float(v) for v in node.get("translation", [0.0, 0.0, 0.0]))
    q = quat_norm(tuple(float(v) for v in node.get("rotation", [0.0, 0.0, 0.0, 1.0])))
    s = tuple(float(v) for v in node.get("scale", [1.0, 1.0, 1.0]))
    return t, q, s


# --------------------------------------------------------------------------------------
# Animation parsing / evaluation
# --------------------------------------------------------------------------------------

class Channel:
    def __init__(self, path, times, values, interp):
        self.path = path
        self.times = [float(t) for t in times]
        self.interp = interp
        if interp == "CUBICSPLINE":
            n = len(values) // 3
            self.vals = [tuple(float(x) for x in values[3 * i + 1]) for i in range(n)]
            self.in_tan = [tuple(float(x) for x in values[3 * i]) for i in range(n)]
            self.out_tan = [tuple(float(x) for x in values[3 * i + 2]) for i in range(n)]
        else:
            self.vals = [tuple(float(x) for x in v) if isinstance(v, (tuple, list)) else (float(v),) for v in values]
            self.in_tan = self.out_tan = None

    @property
    def key_count(self):
        return len(self.times)

    def sample(self, t):
        ts = self.times
        if len(ts) == 1 or t <= ts[0]:
            v = self.vals[0]
            return quat_norm(v) if self.path == "rotation" else v
        if t >= ts[-1]:
            v = self.vals[-1]
            return quat_norm(v) if self.path == "rotation" else v
        i = bisect.bisect_right(ts, t) - 1
        if i >= len(ts) - 1:
            i = len(ts) - 2
        t0, t1 = ts[i], ts[i + 1]
        u = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
        if self.interp == "STEP":
            v = self.vals[i]
            return quat_norm(v) if self.path == "rotation" else v
        if self.interp == "LINEAR":
            a, b = self.vals[i], self.vals[i + 1]
            if self.path == "rotation":
                return quat_slerp(a, b, u)
            return tuple(a[k] + (b[k] - a[k]) * u for k in range(len(a)))
        # CUBICSPLINE: Hermite between p0 and p1 with tangents expressed in value/sec
        h = t1 - t0
        p0, p1 = self.vals[i], self.vals[i + 1]
        m0 = self.out_tan[i]; m1 = self.in_tan[i + 1]
        u2, u3 = u * u, u * u * u
        h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2
        res = tuple(h00 * p0[k] + h10 * h * m0[k] + h01 * p1[k] + h11 * h * m1[k] for k in range(len(p0)))
        return quat_norm(res) if self.path == "rotation" else res


class Clip:
    def __init__(self, index, name, channels, duration, node_names):
        self.index = index
        self.name = name
        self.channels = channels     # list of dict node/path/channel/node_name
        self.duration = duration
        self.node_names = node_names

    def channels_for(self, node_index):
        out = {}
        for ch in self.channels:
            if ch["node"] == node_index and ch["path"] in ("translation", "rotation", "scale"):
                out[ch["path"]] = ch["channel"]
        return out


def parse_animations(j: dict, bin_: bytes, node_names: list[str]):
    clips = []
    for ai, anim in enumerate(j.get("animations", [])):
        chans = []
        duration = 0.0
        for ch in anim.get("channels", []):
            target = ch.get("target", {})
            if "node" not in target or "path" not in target:
                continue
            sampler = anim["samplers"][ch["sampler"]]
            times = read_accessor(j, bin_, sampler["input"])
            values = read_accessor(j, bin_, sampler["output"])
            times = [float(t) for t in (times if isinstance(times, list) else [times])]
            # accessor with count 1 returns scalars; read_accessor returns list; handle VEC tuples
            if times and isinstance(times[0], tuple):
                times = [t[0] for t in times]
            interp = str(sampler.get("interpolation", "LINEAR")).upper()
            if interp not in ("LINEAR", "STEP", "CUBICSPLINE"):
                interp = "LINEAR"
            if interp == "CUBICSPLINE":
                # values are list of VEC tuples, len = 3 * key count
                if not isinstance(values[0], tuple):
                    values = [(v,) for v in values]
            else:
                values = [v if isinstance(v, tuple) else (v,) for v in values]
            ni = int(target["node"])
            path = target["path"]
            chan = Channel(path, times, values, interp)
            if chan.times:
                duration = max(duration, chan.times[-1])
            chans.append({"node": ni, "node_name": node_names[ni], "path": path, "channel": chan, "interp": interp})
        clips.append(Clip(ai, anim.get("name") or f"Clip{ai}", chans, duration, node_names))
    return clips


def uniform_grid(t0: float, t1: float, fps: float) -> list[float]:
    if fps <= 0 or t1 <= t0:
        return [t0]
    frames = max(1, int(round((t1 - t0) * fps)))
    return [t0 + (t1 - t0) * i / frames for i in range(frames + 1)]


def joint_hierarchy_info(j: dict, bin_: bytes):
    nodes = j.get("nodes", [])
    parent = {}
    for i, n in enumerate(nodes):
        for c in n.get("children", []):
            parent[c] = i
    joints = []
    seen = set()
    for skin in j.get("skins", []):
        for ji in skin.get("joints", []):
            if ji not in seen:
                seen.add(ji); joints.append(int(ji))
    if not joints:
        # fall back: any node that is not a mesh node
        joints = [i for i, n in enumerate(nodes) if "mesh" not in n]
    joint_set = set(joints)
    names = []
    dup = set()
    seen_names = set()
    for i, n in enumerate(nodes):
        nm = n.get("name") or f"Node{i}"
        if i in joint_set:
            if nm in seen_names:
                dup.add(nm)
            seen_names.add(nm)
        names.append(nm)
    parent_joint = {}
    for ji in joints:
        p = parent.get(ji)
        while p is not None and p not in joint_set:
            p = parent.get(p)
        parent_joint[ji] = p
    return nodes, parent, joints, joint_set, parent_joint, names, sorted(dup)


def evaluate_clip_seam(clip: Clip, nodes: list[dict], joint_set: set[int], duration: float):
    """Max change between t=0 and t=duration across animated joints (local delta pose)."""
    max_ang, max_pos = 0.0, 0.0
    animated = sorted({ch["node"] for ch in clip.channels})
    for ni in animated:
        if ni not in joint_set:
            continue
        chans = clip.channels_for(ni)
        if not chans:
            continue
        restT, restQ, restS = node_rest(nodes[ni])
        restM = compose_matrix(restT, restQ, restS)
        invRest = mat_inv_rigid(restM)

        def delta(t):
            T = chans["translation"].sample(t) if "translation" in chans else restT
            Q = chans["rotation"].sample(t) if "rotation" in chans else restQ
            S = chans["scale"].sample(t) if "scale" in chans else restS
            cur = compose_matrix(T, quat_norm(Q), S)
            D = mat_mul(invRest, cur)
            return mat_to_quat(D), (D[0][3], D[1][3], D[2][3])

        q0, p0 = delta(0.0)
        q1, p1 = delta(duration)
        max_ang = max(max_ang, math.degrees(quat_angle(q0, q1)))
        max_pos = max(max_pos, math.sqrt(sum((p0[k] - p1[k]) ** 2 for k in range(3))))
    return max_ang, max_pos


def select_clip(clips: list[Clip], sel: str | None) -> Clip:
    if not clips:
        raise GlbError("no animations found in file")
    if sel is None:
        if len(clips) == 1:
            return clips[0]
        raise GlbError("file has multiple clips; choose one with --clip <name|index>: " + ", ".join(f"{c.index}:{c.name}" for c in clips))
    if sel.isdigit():
        idx = int(sel)
        if 0 <= idx < len(clips):
            return clips[idx]
    for c in clips:
        if c.name == sel:
            return c
    raise GlbError("clip not found: " + sel + " (available: " + ", ".join(c.name for c in clips) + ")")


# --------------------------------------------------------------------------------------
# inspect
# --------------------------------------------------------------------------------------

def cmd_inspect(args):
    j, bin_, was_bin = load_gltf(args.file)
    nodes = j.get("nodes", [])
    base = {"file": str(args.file), "binary_glb": was_bin, "generator": j.get("asset", {}).get("generator")}
    _, _, joints, joint_set, parent_joint, names, dup = joint_hierarchy_info(j, bin_)
    base["skins"] = [{"name": s.get("name"), "joints": len(s.get("joints", []))} for s in j.get("skins", [])]
    base["joint_count"] = len(joints)
    base["joint_names"] = [names[i] for i in joints]
    if dup:
        base["warnings"] = base.get("warnings", []) + ["duplicate joint names: " + ", ".join(dup)]
    base["meshes"] = len(j.get("meshes", []))
    base["primitives"] = sum(len(m.get("primitives", [])) for m in j.get("meshes", []))
    base["materials"] = len(j.get("materials", []))
    base["images"] = len(j.get("images", []))
    prim_with_skin = 0
    prim_without_skin = 0
    for m in j.get("meshes", []):
        for p in m.get("primitives", []):
            at = p.get("attributes", {})
            if "JOINTS_0" in at and "WEIGHTS_0" in at:
                prim_with_skin += 1
            else:
                prim_without_skin += 1
    base["primitives_with_skin_attributes"] = prim_with_skin
    base["primitives_without_skin_attributes"] = prim_without_skin
    base["images_embedded"] = sum(1 for im in j.get("images", []) if "bufferView" in im)
    clips = parse_animations(j, bin_, names)
    anims = []
    for c in clips:
        used_nodes = {}
        warns = []
        for ch in c.channels:
            ent = used_nodes.setdefault(ch["node"], {"node": ch["node_name"], "paths": []})
            ent["paths"].append({"path": ch["path"], "keys": ch["channel"].key_count, "interp": ch["interp"],
                                 "t0": ch["channel"].times[0], "t1": ch["channel"].times[-1]})
            if ch["path"] == "scale":
                warns.append(f"scale channel on {ch['node_name']} (Roblox bone animation has no scale channel)")
            if ch["node"] not in joint_set:
                warns.append(f"animation targets non-joint node {ch['node_name']}")
        seam_ang, seam_pos = evaluate_clip_seam(c, nodes, joint_set, c.duration)
        a = {"index": c.index, "name": c.name, "duration": round(c.duration, 6),
             "channel_count": len(c.channels), "targets": list(used_nodes.values()),
             "loop_seam": {"max_rotation_deg": round(seam_ang, 5), "max_translation": round(seam_pos, 6)},
             "warnings": sorted(set(warns))}
        anims.append(a)
    base["animations"] = anims
    print(json.dumps(base, indent=1, ensure_ascii=False))


# --------------------------------------------------------------------------------------
# key fitting (error-bounded sparse reduction)
# --------------------------------------------------------------------------------------

def _fit_segment_indices(times, keys, err_fn, tol):
    """Top-down error-bounded key subset selection. Returns sorted kept indices."""
    n = len(keys)
    if n <= 2:
        return list(range(n))
    keep = {0, n - 1}
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        worst_err, worst_i = 0.0, None
        ta, tb = times[a], times[b]
        # error sampled at intermediate source keys and midpoints between source keys
        for i in range(a + 1, b):
            span = tb - ta
            u = 0.0 if span == 0 else (times[i] - ta) / span
            e = err_fn(keys[a], keys[b], u, i, i, 0.0)
            if e > worst_err:
                worst_err, worst_i = e, i
            # midpoint between source key i and i+1 (if still inside a..b)
            if i + 1 < b:
                tm = 0.5 * (times[i] + times[i + 1])
                um = 0.0 if span == 0 else (tm - ta) / span
                e2 = err_fn(keys[a], keys[b], um, i, i + 1, (tm - times[i]) / (times[i + 1] - times[i]) if times[i + 1] != times[i] else 0.0)
                if e2 > worst_err:
                    worst_err, worst_i = e2, i
        if worst_err > tol and worst_i is not None and a < worst_i < b:
            keep.add(worst_i)
            stack.append((a, worst_i)); stack.append((worst_i, b))
    return sorted(keep)


def fit_quat_keys(keys, tol_rad):
    """keys: [(t, quat)] -> subset with slerp error <= tol_rad at tested points."""
    if tol_rad is None or tol_rad <= 0 or len(keys) <= 2:
        return list(keys), 0.0
    times = [k[0] for k in keys]
    qs = [quat_norm(k[1]) for k in keys]

    def err(qa, qb, u, i, j, w):
        pred = quat_slerp(qa, qb, u)
        actual = quat_slerp(qs[i], qs[j], w) if i != j else qs[i]
        return quat_angle(pred, actual)

    keep = _fit_segment_indices(times, qs, err, tol_rad)
    # measure resulting max error over the same test points
    maxe = 0.0
    for seg in range(len(keep) - 1):
        a, b = keep[seg], keep[seg + 1]
        for i in range(a + 1, b):
            u = (times[i] - times[a]) / (times[b] - times[a])
            maxe = max(maxe, quat_angle(quat_slerp(qs[a], qs[b], u), qs[i]))
            if i + 1 < b:
                tm = 0.5 * (times[i] + times[i + 1])
                um = (tm - times[a]) / (times[b] - times[a])
                w = (tm - times[i]) / (times[i + 1] - times[i])
                maxe = max(maxe, quat_angle(quat_slerp(qs[a], qs[b], um), quat_slerp(qs[i], qs[i + 1], w)))
    return [(keys[i][0], qs[i]) for i in keep], math.degrees(maxe)


def fit_vec_keys(keys, tol):
    if tol is None or tol <= 0 or len(keys) <= 2:
        return list(keys), 0.0
    times = [k[0] for k in keys]
    vs = [k[1] for k in keys]
    dim = len(vs[0])

    def lerp(a, b, u):
        return tuple(a[k] + (b[k] - a[k]) * u for k in range(dim))

    def dist(a, b):
        return math.sqrt(sum((a[k] - b[k]) ** 2 for k in range(dim)))

    def err(va, vb, u, i, j, w):
        pred = lerp(va, vb, u)
        actual = lerp(vs[i], vs[j], w) if i != j else vs[i]
        return dist(pred, actual)

    keep = _fit_segment_indices(times, vs, err, tol)
    maxe = 0.0
    for seg in range(len(keep) - 1):
        a, b = keep[seg], keep[seg + 1]
        for i in range(a + 1, b):
            u = (times[i] - times[a]) / (times[b] - times[a])
            maxe = max(maxe, dist(lerp(vs[a], vs[b], u), vs[i]))
            if i + 1 < b:
                tm = 0.5 * (times[i] + times[i + 1])
                um = (tm - times[a]) / (times[b] - times[a])
                w = (tm - times[i]) / (times[i + 1] - times[i])
                maxe = max(maxe, dist(lerp(vs[a], vs[b], um), lerp(vs[i], vs[i + 1], w)))
    return [(keys[i][0], vs[i]) for i in keep], maxe


# --------------------------------------------------------------------------------------
# export-lua
# --------------------------------------------------------------------------------------

def lua_str(s: str) -> str:
    s = str(s)
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif o < 32 or o == 127:
            out.append(f"\\{o:03d}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def fmt_num(v: float, sig: int = 8) -> str:
    if abs(v) < 5e-13:
        return "0"
    s = f"{v:.{sig}g}"
    return s


def pack_quat_hex(keys) -> str:
    out = []
    for _, q in keys:
        for c in q:
            iv = int(round(max(-1.0, min(1.0, float(c))) * 32767.0))
            if iv < 0:
                iv += 65536
            out.append(f"{iv & 0xFFFF:04x}")
    return "".join(out)


def lua_quat_decoder() -> str:
    return r'''
local function quats_from_hex(hex, n)
  local out = table.create(n)
  local p = 1
  for i = 1, n do
    local x = tonumber(string.sub(hex, p, p + 3), 16); p += 4
    local y = tonumber(string.sub(hex, p, p + 3), 16); p += 4
    local z = tonumber(string.sub(hex, p, p + 3), 16); p += 4
    local w = tonumber(string.sub(hex, p, p + 3), 16); p += 4
    if x >= 32768 then x -= 65536 end
    if y >= 32768 then y -= 65536 end
    if z >= 32768 then z -= 65536 end
    if w >= 32768 then w -= 65536 end
    out[i] = CFrame.new(0, 0, 0, x / 32767, y / 32767, z / 32767, w / 32767)
  end
  return out
end
'''


def build_export_data(clip: Clip, nodes, joint_set, parent_joint, names, resample_fps=None, cubic_fps=60.0):
    """Evaluate/sample the clip and produce per-joint delta curves + shared sampling info."""
    # Build sample times
    has_cubic = any(ch["interp"] == "CUBICSPLINE" for ch in clip.channels)
    if resample_fps:
        grid = uniform_grid(0.0, clip.duration, resample_fps)
    else:
        tset = set()
        for ch in clip.channels:
            if ch["path"] == "scale":
                continue
            if has_cubic and ch["interp"] == "CUBICSPLINE":
                for t in uniform_grid(ch["channel"].times[0], ch["channel"].times[-1], cubic_fps):
                    tset.add(round(t, 9))
            else:
                for t in ch["channel"].times:
                    tset.add(round(t, 9))
        grid = sorted(tset)
    # ensure t=0 and duration exist if channels cover them
    if clip.duration > 0 and grid and grid[0] > 0:
        grid.insert(0, 0.0)
    joints = []  # dicts with data
    warnings = []
    # group channels by node
    by_node = {}
    for ch in clip.channels:
        by_node.setdefault(ch["node"], {})[ch["path"]] = ch
    for ni in sorted(by_node.keys()):
        if ni not in joint_set:
            warnings.append(f"skipped non-joint target {names[ni]}")
            continue
        chans = by_node[ni]
        if "scale" in chans:
            warnings.append(f"skipped scale channel on {names[ni]}")
        if "rotation" not in chans and "translation" not in chans:
            continue
        restT, restQ, restS = node_rest(nodes[ni])
        restM = compose_matrix(restT, restQ, restS)
        invRest = mat_inv_rigid(restM)
        rot_keys, pos_keys = [], []
        prev_q = None
        for t in grid:
            T = chans["translation"]["channel"].sample(t) if "translation" in chans else restT
            Q = chans["rotation"]["channel"].sample(t) if "rotation" in chans else restQ
            S = chans["scale"]["channel"].sample(t) if "scale" in chans else restS
            cur = compose_matrix(T, quat_norm(Q), S)
            D = mat_mul(invRest, cur)
            dq = mat_to_quat(D)
            dp = (D[0][3], D[1][3], D[2][3])
            if prev_q is not None and quat_dot(prev_q, dq) < 0:
                dq = tuple(-v for v in dq)
            prev_q = dq
            rot_keys.append((t, dq)); pos_keys.append((t, dp))
        # determine whether rotation / position curves are actually needed
        max_rot_dev = max(quat_angle(q, (0.0, 0.0, 0.0, 1.0)) for _, q in rot_keys)
        max_rot_var = max(quat_angle(rot_keys[0][1], q) for _, q in rot_keys)
        max_pos = max(math.sqrt(sum(c * c for c in p)) for _, p in pos_keys)
        max_pos_var = max(math.sqrt(sum((p[k] - pos_keys[0][1][k]) ** 2 for k in range(3))) for _, p in pos_keys)
        need_rot = ("rotation" in chans) and (max_rot_dev > 1e-5 or max_rot_var > 1e-5)
        need_pos = max_pos > 1e-5 or max_pos_var > 1e-5
        if not need_rot and not need_pos:
            continue
        # Use Constant only when the joint's motion for that transform is purely a STEP channel;
        # mixed or resampled/cubic channels use Linear keys.
        rot_interp = "Constant" if ("rotation" in chans and chans["rotation"]["interp"] == "STEP" and "translation" not in chans) else "Linear"
        pos_interp = "Constant" if ("translation" in chans and chans["translation"]["interp"] == "STEP" and "rotation" not in chans) else "Linear"
        pj = parent_joint.get(ni)
        joints.append({
            "node": ni, "name": names[ni], "parent_node": pj, "parent_name": names[pj] if pj is not None else None,
            "rot": rot_keys if need_rot else [], "pos": pos_keys if need_pos else [],
            "rot_interp": rot_interp, "pos_interp": pos_interp,
        })
    return joints, grid, warnings


def make_publish_lua(export, asset_name, description, mode, parent_path, group_id, user_id, clip_name):
    joints = export["joints"]
    by_name = {jn["name"]: jn for jn in joints}
    # folders needed: all ancestors within joints of animated joints
    parent_name = {jn["name"]: jn["parent_name"] for jn in joints}
    # Parent names must refer to actual joints even if parent has no curve; rebuild using full node hierarchy
    needed = []
    seen = set()
    def add_path(name, pname):
        if name in seen:
            return
        seen.add(name)
        if pname is not None:
            # pname may not be in joints; find nearest ancestor via export node parent map
            pass
    # We carry parent_name for animated joints; for ancestors without curves, derive from export["joint_parents"]
    jp = export["joint_parent_name_by_name"]  # name -> parent joint name or None
    order = []
    def visit(name):
        if name in order:
            return
        p = jp.get(name)
        if p is not None:
            visit(p)
        order.append(name)
    for jn in joints:
        visit(jn["name"])
    lines = []
    warnings = []
    total_keys = 0
    for jn in joints:
        if jn["rot"]:
            total_keys += len(jn["rot"])
        if jn["pos"]:
            total_keys += len(jn["pos"])
    lines.append('local HttpService = game:GetService("HttpService")')
    lines.append('local AssetService = game:GetService("AssetService")')
    lines.append(f'local NAME = {lua_str(asset_name)}')
    lines.append(f'local DESC = {lua_str(description or "")}')
    lines.append(f'local MODE = {lua_str(mode)}')
    if mode == "local":
        lines.append(f'local PARENT_PATH = {lua_str(parent_path)}')
    lines.append(f'local CLIP_NAME = {lua_str(clip_name)}')
    lines.append(lua_quat_decoder())
    lines.append('local ca = Instance.new("CurveAnimation"); ca.Name = NAME')
    lines.append("local folders = {}")
    folder_var = {}
    for idx, name in enumerate(order, 1):
        var = f"f{idx}"
        folder_var[name] = var
        p = jp.get(name)
        parent_expr = f"folders[{lua_str(p)}]" if p is not None and p in folder_var else "ca"
        lines.append(f"local {var} = Instance.new(\"Folder\"); {var}.Name = {lua_str(name)}; {var}.Parent = {parent_expr}; folders[{lua_str(name)}] = {var}")
    for jn in joints:
        name = jn["name"]; var = folder_var[name]
        if jn["rot"]:
            keys = jn["rot"]
            hexs = pack_quat_hex(keys)
            ts = ", ".join(fmt_num(t) for t, _ in keys)
            mode_enum = "Constant" if jn["rot_interp"] == "Constant" else "Linear"
            lines.append(f"do -- {name} rotation ({len(keys)} keys)")
            lines.append(f"local rc = Instance.new(\"RotationCurve\"); rc.Name = \"Rotation\"; rc.Parent = {var}")
            lines.append(f"local ts = {{{ts}}}")
            lines.append(f"local qs = quats_from_hex({lua_str(hexs)}, {len(keys)})")
            lines.append(f"local mode = Enum.KeyInterpolationMode.{mode_enum}")
            lines.append("for i = 1, #ts do rc:InsertKey(RotationCurveKey.new(ts[i], qs[i], mode)) end")
            lines.append("end")
        if jn["pos"]:
            keys = jn["pos"]
            ts = ", ".join(fmt_num(t) for t, _ in keys)
            xs = ", ".join(fmt_num(p[0]) for _, p in keys)
            ys = ", ".join(fmt_num(p[1]) for _, p in keys)
            zs = ", ".join(fmt_num(p[2]) for _, p in keys)
            mode_enum = "Constant" if jn.get("pos_interp") == "Constant" else "Linear"
            lines.append(f"do -- {name} position ({len(keys)} keys)")
            lines.append(f"local vc = Instance.new(\"Vector3Curve\"); vc.Name = \"Position\"; vc.Parent = {var}")
            lines.append(f"local ts = {{{ts}}}")
            lines.append(f"local xs = {{{xs}}}")
            lines.append(f"local ys = {{{ys}}}")
            lines.append(f"local zs = {{{zs}}}")
            lines.append(f"local mode = Enum.KeyInterpolationMode.{mode_enum}")
            lines.append("local kx, ky, kz = table.create(#ts), table.create(#ts), table.create(#ts)")
            lines.append("for i = 1, #ts do kx[i] = FloatCurveKey.new(ts[i], xs[i], mode); ky[i] = FloatCurveKey.new(ts[i], ys[i], mode); kz[i] = FloatCurveKey.new(ts[i], zs[i], mode) end")
            lines.append("vc:X():SetKeys(kx); vc:Y():SetKeys(ky); vc:Z():SetKeys(kz)")
            lines.append("end")
    if mode == "local":
        lines.append(r'''
local first, rest = string.match(PARENT_PATH, "^([^%.]+)%.?(.*)$")
local root = nil
if first then
  local ok, svc = pcall(function() return game:GetService(first) end)
  if ok and svc then root = svc end
end
if not root and first then root = game:FindFirstChild(first) end
if not root then ca:Destroy(); return "ERR parent path not found: " .. PARENT_PATH end
if rest and rest ~= "" then
  for seg in string.gmatch(rest, "[^%.]+") do
    root = root:FindFirstChild(seg)
    if not root then ca:Destroy(); return "ERR parent path not found: " .. PARENT_PATH end
  end
end
ca.Parent = root
return HttpService:JSONEncode({ok = true, mode = "local", clip = CLIP_NAME, path = ca:GetFullName(), curves = #folderList, keys = TOTAL_KEYS})
'''.replace("#folderList", str(len(order))).replace("TOTAL_KEYS", str(total_keys)))
    else:
        if group_id:
            creator = f"CreatorType = Enum.AssetCreatorType.Group, CreatorId = {int(group_id)},"
        elif user_id:
            creator = f"CreatorType = Enum.AssetCreatorType.User, CreatorId = {int(user_id)},"
        else:
            creator = ""
        lines.append(f'''
local ok, res = pcall(function()
  return AssetService:CreatePlatformContentAsync(ca, Enum.AssetType.Animation, {{
    Name = NAME,
    Description = DESC,
    {creator}
  }})
end)
ca:Destroy()
if not ok then
  return "ERR " .. tostring(res)
end
return HttpService:JSONEncode({{ok = true, mode = "published", clip = CLIP_NAME, uri = tostring(res.Uri or res), name = NAME, curves = {len(order)}, keys = {total_keys}}})
''')
    return "\n".join(lines), warnings, total_keys


def cmd_export_lua(args):
    j, bin_, _ = load_gltf(args.file)
    nodes = j.get("nodes", [])
    _, parent, joints, joint_set, parent_joint, names, dup = joint_hierarchy_info(j, bin_)
    clips = parse_animations(j, bin_, names)
    clip = select_clip(clips, args.clip)
    export_joints, grid, warnings = build_export_data(clip, nodes, joint_set, parent_joint, names,
                                                      resample_fps=args.resample, cubic_fps=args.cubic_samples)
    # full joint parent-name map for folder hierarchy (joint links only)
    joint_parent_name = {}
    for ji in joints:
        p = parent_joint.get(ji)
        joint_parent_name[names[ji]] = names[p] if p is not None else None
    fit_report = {"applied": bool(args.fit_angle or args.fit_pos), "max_angle_deg": 0.0, "max_pos": 0.0, "joints": []}
    for jn in export_joints:
        src_rot = len(jn["rot"]); src_pos = len(jn["pos"])
        if jn["rot"] and args.fit_angle and args.fit_angle > 0 and jn["rot_interp"] != "Constant":
            newrot, err = fit_quat_keys(jn["rot"], math.radians(args.fit_angle))
            jn["rot"] = newrot
            fit_report["max_angle_deg"] = max(fit_report["max_angle_deg"], err)
        if jn["pos"] and args.fit_pos and args.fit_pos > 0 and jn.get("pos_interp") != "Constant":
            newpos, err = fit_vec_keys(jn["pos"], args.fit_pos)
            jn["pos"] = newpos
            fit_report["max_pos"] = max(fit_report["max_pos"], err)
        if jn["rot"] or jn["pos"]:
            fit_report["joints"].append({"joint": jn["name"], "rot_keys": [src_rot, len(jn["rot"])], "pos_keys": [src_pos, len(jn["pos"])]})
    export = {"joints": export_joints, "joint_parent_name_by_name": joint_parent_name}
    # loop seam check on source pose endpoints (delta)
    seam_ang, seam_pos = evaluate_clip_seam(clip, nodes, joint_set, clip.duration)
    loop_ok = (seam_ang <= args.seam_angle) and (seam_pos <= args.seam_pos)
    asset_name = args.asset_name or clip.name
    desc = args.description if args.description is not None else f"{asset_name} (from {pathlib.Path(args.file).name}, clip {clip.name})"
    mode = "local" if args.no_publish else "publish"
    lua, lua_warnings, total_keys = make_publish_lua(export, asset_name, desc, mode, args.parent_path, args.group_id, args.user_id, clip.name)
    if args.out == "-":
        sys.stdout.write(lua)
    else:
        pathlib.Path(args.out).write_text(lua, encoding="utf-8")
    report = {
        "file": str(args.file), "clip": clip.name, "clip_index": clip.index, "duration": round(clip.duration, 6),
        "asset_name": asset_name, "mode": mode, "out": args.out, "lua_bytes": len(lua.encode("utf-8")),
        "source_keys_sampling_grid": len(grid),
        "curves": [{"joint": jn["name"], "rotation_keys": len(jn["rot"]), "position_keys": len(jn["pos"]), "rotation_interp": jn["rot_interp"]} for jn in export_joints],
        "fit": fit_report,
        "loop": {"checked": bool(args.loop), "required": bool(args.loop), "max_rotation_deg": round(seam_ang, 5),
                 "max_translation": round(seam_pos, 6), "tolerance_angle_deg": args.seam_angle, "tolerance_pos": args.seam_pos,
                 "passes": bool(loop_ok) if args.loop else None,
                 "note": None if args.loop else "clip not marked as loop; endpoints are allowed to differ"},
        "warnings": warnings + lua_warnings,
    }
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.report:
        pathlib.Path(args.report).write_text(text, encoding="utf-8")
    if args.out != "-":
        print(text)
    else:
        sys.stderr.write(text + "\n")
    if args.loop and not loop_ok:
        sys.exit(2)


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def cmd_strip(args):
    j, bin_, _ = load_gltf(args.input)
    removed = len(j.get("animations", []))
    j.pop("animations", None)
    n = write_glb(j, bin_, args.output)
    print(json.dumps({"input": str(args.input), "output": str(args.output), "removed_animations": removed, "bytes": n}))


def cmd_gltf_to_glb(args):
    j, bin_, was_bin = load_gltf(args.input)
    if args.strip_animations:
        j.pop("animations", None)
    n = write_glb(j, bin_, args.output)
    print(json.dumps({"input": str(args.input), "output": str(args.output), "was_already_glb": was_bin, "bytes": n}))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Inspect/prepare GLB animations and build Roblox CurveAnimation Lua.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inspect", help="summarise skeleton, meshes, textures and animation clips")
    p.add_argument("file")
    p.add_argument("--json", action="store_true", help="(always JSON; accepted for convenience)")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("strip-animations", help="write a copy of a GLB/glTF without animations")
    p.add_argument("input"); p.add_argument("output")
    p.set_defaults(func=cmd_strip)

    p = sub.add_parser("gltf-to-glb", help="repack JSON glTF into binary GLB")
    p.add_argument("input"); p.add_argument("output")
    p.add_argument("--strip-animations", action="store_true")
    p.set_defaults(func=cmd_gltf_to_glb)

    p = sub.add_parser("export-lua", help="generate Luau that builds/publishes a native CurveAnimation")
    p.add_argument("file")
    p.add_argument("--clip", default=None, help="clip name or 0-based index (optional if file has one clip)")
    p.add_argument("--out", required=True, help="output .lua path, or - for stdout")
    p.add_argument("--asset-name", default=None, help="Roblox animation asset / CurveAnimation name (default: clip name)")
    p.add_argument("--description", default=None)
    p.add_argument("--group-id", default=None, help="publish under this group (CreatorType Group)")
    p.add_argument("--user-id", default=None, help="publish under this user (CreatorType User)")
    p.add_argument("--no-publish", action="store_true", help="leave the CurveAnimation under --parent-path instead of publishing")
    p.add_argument("--parent-path", default="ServerStorage", help="parent for --no-publish (default ServerStorage)")
    p.add_argument("--loop", action="store_true", help="require first/last pose to match within seam tolerances")
    p.add_argument("--seam-angle", type=float, default=0.05, help="loop seam rotation tolerance in degrees (default 0.05)")
    p.add_argument("--seam-pos", type=float, default=0.001, help="loop seam translation tolerance in model units (default 0.001)")
    p.add_argument("--fit-angle", type=float, default=None, help="optional sparse-key fit tolerance for rotations, in degrees (e.g. 0.25)")
    p.add_argument("--fit-pos", type=float, default=None, help="optional sparse-key fit tolerance for translations, in model units (e.g. 0.01)")
    p.add_argument("--resample", type=float, default=None, help="resample all channels uniformly at this fps before curve creation")
    p.add_argument("--cubic-samples", type=float, default=60.0, help="sampling fps used to convert CUBICSPLINE channels (default 60)")
    p.add_argument("--report", default=None, help="write the JSON report to this file too")
    p.set_defaults(func=cmd_export_lua)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except GlbError as e:
        sys.stderr.write("error: " + str(e) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
