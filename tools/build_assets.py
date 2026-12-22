#!/usr/bin/env python3
"""Build a compact browser asset pack from the archived Rec Room Unity data.unity3d.

Usage:
    python3 tools/build_assets.py --bundle /tmp/rec-work/extracted/data.unity3d \
        --export /tmp/rec-work/export --out assets

Requires UnityPy, Pillow and PyAV (pip install UnityPy Pillow av).

The pack contains, for every room:
  * real Unity static-batch and prop geometry, positioned in world space,
  * vertex colours baked from real _MainTex diffuse textures and the real
    baked lightmap atlas (UV1 * renderer lightmap tiling/offset),
  * the real sky/fog settings from Unity RenderSettings.
And for sound effects / music:
  * the original AudioClip m4a/AAC samples transcoded to mono MP3.

Everything is emitted as base64 text so Magnolia's string-based fs.readFile and
the browser's fetch() can serve it without binary transport issues.
"""

import argparse
import base64
import json
import math
import re
import statistics
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

import av
import UnityPy
from PIL import Image, ImageDraw
from UnityPy.helpers.MeshHelper import MeshHandler

ROOMS = {
    "charades": "level8",
    "discgolf": "level17",
    "discmini": "level18",
    "dodgeball": "level4",
    "dorm": "level10",
    "eventroom": "level15",
    "homestead": "level12",
    "karts": "level13",
    "lockerroom": "level7",
    "paddleball": "level5",
    "quarry": "level14",
    "quest": "level16",
    "river": "level9",
    "soccer": "level11",
}

# Selected original AudioClip names, grouped by where they are heard.
AUDIO_CLIPS = [
    # countdowns, match flow, UI
    "1 down", "2 down", "3 down", "4 down", "5 down", "321Go", "CoundownBlip01",
    "DodgeballCountDownBeep", "DodgeballMatchStart", "DodgeballMatchEnd",
    "DodgeballCrowdAmbience", "UIClick01", "UIOpen", "Menu Click 02",
    "Menu Open 01", "Game on", "Game over", "Winner", "ScoreSFX", "Fail",
    "DingDing", "ObjectiveNotification01", "CrowdCheer01", "Final round",
    "Tie game", "Match point", "Overtime", "Sudden death",
    # dodgeball / general physics & teleport
    "Throw01", "Catch01", "dodgeball_PlayerHit_01", "OutSFX", "Out",
    "Bounce01", "Bounce02", "Bounce03", "HitSound01", "Impact01",
    "GenericTeleport01", "Teleport01", "Teleport02", "HighFive",
    # paddleball (ping pong)
    "pingpongballhitpaddle", "pingpongballhittable", "pingpongballhitfloor",
    "RacketHit01", "ActivityTitle_PaddleBall",
    # soccer / capture the flag / basketball
    "Soccer_Goal01", "Soccer_HitBallHeavy_01", "Soccer_HitBallLight_01",
    "Soccer_BallHitsFloor_01", "BasketballBounce01", "Whistle01",
    "Blue team scores", "Red team scores", "Blue team wins", "Red team wins",
    "Blue flag taken", "Red flag taken", "Blue flag returned", "Red flag returned",
    # paintball
    "PaintballShoot01", "PaintballShotgunFire02", "PaintballShotgunReload01",
    "PaintballPlayerHit01", "PaintballEnvironmentHit01", "PaintballMisfire01",
    "PaintballGrenade02", "paintballPistol_hitEnvironment", "paintballShield_hit",
    "Paintball_ambiance_quarry",
    # charades / disc golf / quest / karts
    "Charades_ButtonPress", "Charades_TeamScoreUp", "Cards_Shuffle",
    "DartHit01", "Goal", "LevelUp01", "Quest_Crossbow_fire01", "Rifle_fire01",
    "Hit", "KartRacing_EngineIdle", "KartRacing_EngineAccelerate3",
    "KartRacing_Horn01", "KartRacing_EngineStart",
    # music & ambience
    "ActivityTitleJingle", "OOBE_IntroSong", "SportFunk04", "Music_Electar",
    "Track - SportDub01", "Track - SportFunk02b", "MUS_BGM_3DCharades",
    "SFX_ScoreboardLoop_Mono", "AmbianceLightCrowd",
]

MAX_TRIANGLES = {"dodgeball": 48000}
DEFAULT_MAX_TRIANGLES = 26000
MAX_PROP_TRIANGLES = 2400
MAX_PROPS = 18
MAX_VERTS_PER_CHUNK = 58000
POS_SCALE = 50.0  # 1/50 m = 2 cm quantization


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name or "").strip("_") or "unnamed"


def qmul(a, b):
    return [
        a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
        a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
        a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
        a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
    ]


def qrot(q, v):
    c = [-q[0], -q[1], -q[2], q[3]]
    return qmul(qmul(q, [v[0], v[1], v[2], 0]), c)[:3]


class Bundle:
    """Minimal PPtr resolver for UnityFS serialized files."""

    def __init__(self, path):
        self.env = UnityPy.load(str(path))
        self.bundle = list(self.env.files.values())[0]
        self.meshes = {}
        self.mesh_info = {}
        for obj in self.env.objects:
            if obj.type.name == "Mesh":
                try:
                    tt = obj.read_typetree()
                except Exception:
                    continue
                key = (obj.assets_file.name, obj.path_id)
                self.meshes[key] = obj
                subs = tt.get("m_SubMeshes") or []
                self.mesh_info[key] = {
                    "name": tt.get("m_Name") or "",
                    "submeshes": subs,
                    "tris": sum(s["indexCount"] for s in subs) // 3,
                }

    def resolve(self, sf, pptr):
        fid = pptr.get("m_FileID", 0)
        pid = pptr.get("m_PathID", 0)
        if fid == 0:
            return (sf.name, pid)
        exts = getattr(sf, "externals", None) or []
        if not (1 <= fid <= len(exts)):
            return None
        path = exts[fid - 1].path or exts[fid - 1].name or ""
        fname = path.rsplit("/", 1)[-1]
        if fname == "library/unity default resources" or fname not in self.bundle.files:
            return None
        return (fname, pid)

    def mesh_of(self, sf, pptr):
        key = self.resolve(sf, pptr)
        if key and key in self.meshes:
            return key, self.meshes[key]
        return None, None


def world_matrices(scene):
    """World position/quaternion/scale for every object index in a scene JSON."""
    objs = scene["objects"]
    memo = {}

    def at(i):
        if i in memo:
            return memo[i]
        o = objs[i]
        p = o.get("position", [0, 0, 0])
        q = o.get("rotation", [0, 0, 0, 1])
        sc = o.get("scale", [1, 1, 1])
        par = o.get("parent", -1)
        if par >= 0:
            w = at(par)
            r = qrot(w["q"], [p[k] * w["s"][k] for k in range(3)])
            res = {
                "p": [w["p"][k] + r[k] for k in range(3)],
                "q": qmul(w["q"], q),
                "s": [w["s"][k] * sc[k] for k in range(3)],
            }
        else:
            res = {"p": p, "q": q, "s": sc}
        memo[i] = res
        return res

    for i in range(len(objs)):
        at(i)
    return memo


class TextureCache:
    def __init__(self, tex_dir):
        self.dir = Path(tex_dir)
        self.cache = {}

    def get(self, name):
        if not name:
            return None
        key = safe_name(name)
        if key not in self.cache:
            path = self.dir / (key + ".png")
            try:
                self.cache[key] = Image.open(path).convert("RGB")
            except Exception:
                self.cache[key] = None
        return self.cache[key]

    def sample(self, name, u, v, fallback=(0.72, 0.68, 0.64)):
        im = self.get(name)
        if im is None:
            return fallback
        u = u % 1.0
        v = v % 1.0
        x = min(im.width - 1, int(u * im.width))
        y = min(im.height - 1, int((1.0 - v) * im.height))
        return tuple(c / 255.0 for c in im.getpixel((x, y)))


class MaterialCache:
    """Real Unity Material properties: _Color tint and _MainTex scale/offset."""

    def __init__(self, bundle):
        self.by_name = {}
        for obj in bundle.env.objects:
            if obj.type.name != "Material":
                continue
            try:
                t = obj.read_typetree()
            except Exception:
                continue
            name = t.get("m_Name") or ""
            if not name or name in self.by_name:
                continue
            props = t.get("m_SavedProperties") or {}
            colors = dict(props.get("m_Colors") or [])
            texs = dict(props.get("m_TexEnvs") or [])
            col = colors.get("_Color") or {"r": 1.0, "g": 1.0, "b": 1.0}
            main = texs.get("_MainTex") or {}
            scale = main.get("m_Scale") or {"x": 1.0, "y": 1.0}
            offset = main.get("m_Offset") or {"x": 0.0, "y": 0.0}
            if isinstance(col, (list, tuple)):
                col = {"r": col[0], "g": col[1], "b": col[2]}
            if isinstance(scale, (list, tuple)):
                scale = {"x": scale[0], "y": scale[1]}
            if isinstance(offset, (list, tuple)):
                offset = {"x": offset[0], "y": offset[1]}
            tex_pptr = main.get("m_Texture") or {}
            if isinstance(tex_pptr, (list, tuple)) and len(tex_pptr) == 2:
                tex_pptr = {"m_FileID": tex_pptr[0], "m_PathID": tex_pptr[1]}
            tex_key = bundle.resolve(obj.assets_file, tex_pptr)
            tex_name = ""
            if tex_key and tex_key in bundle.env.objects:
                try:
                    tex_name = bundle.env.objects[tex_key].read_typetree().get("m_Name") or ""
                except Exception:
                    pass
            self.by_name[name] = {
                "color": [col.get("r", 1.0), col.get("g", 1.0), col.get("b", 1.0)],
                "scale": [scale.get("x", 1.0), scale.get("y", 1.0)],
                "offset": [offset.get("x", 0.0), offset.get("y", 0.0)],
                "tex": tex_name or None,
            }

    def info(self, name):
        return self.by_name.get(name) or {
            "color": [1.0, 1.0, 1.0],
            "scale": [1.0, 1.0],
            "offset": [0.0, 0.0],
            "tex": None,
        }


class Atlas:
    """Packs diffuse textures or baked lightmaps into one JPEG atlas with UV rects."""

    def __init__(self, texdir, size=1024):
        self.dir = Path(texdir)
        self.size = size
        self.canvas = Image.new("RGB", (size, size), (255, 255, 255))
        self.rects = {}

    def build(self, names, max_cell=256, key_fn=None, load_fn=None):
        names = sorted(set(n for n in names if n))
        if not names:
            return
        cell = max_cell
        cols = max(1, int(math.sqrt(len(names))))
        rows = math.ceil(len(names) / cols)
        while cell * cols > self.size or cell * rows > self.size:
            cell //= 2
        if cell < 16:
            cell = 16
        cols = self.size // cell
        for i, name in enumerate(names):
            c, r = i % cols, i // cols
            x0, y0 = c * cell, r * cell
            im = None
            if load_fn:
                im = load_fn(name)
            else:
                p = self.dir / (safe_name(name) + ".png")
                try:
                    im = Image.open(p).convert("RGB")
                except Exception:
                    im = None
            if im is not None:
                # Unity UV v=0 is the bottom of the texture; WebGL with
                # UNPACK_FLIP_Y_WEBGL=0 reads t=0 from the top row of the image.
                im = im.resize((cell - 2, cell - 2), Image.LANCZOS)
                im = im.transpose(Image.FLIP_TOP_BOTTOM)
                self.canvas.paste(im, (x0 + 1, y0 + 1))
            u0 = (x0 + 1) / self.size
            v0 = (y0 + 1) / self.size
            w = (cell - 2) / self.size
            h = (cell - 2) / self.size
            key = key_fn(name) if key_fn else name
            self.rects[key] = [round(u0, 6), round(v0, 6), round(w, 6), round(h, 6)]

    def jpeg(self, quality=76):
        import io
        buf = io.BytesIO()
        self.canvas.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def renderer_by_lmo(scene):
    by_lmo = defaultdict(list)
    for i, o in enumerate(scene["objects"]):
        mr = o.get("meshrenderer")
        if mr:
            key = tuple(round(float(x), 5) for x in mr["lightmap_offset"])
            by_lmo[key].append((i, o))
    return by_lmo


def submesh_renderers(bundle, scene, level, by_lmo):
    """Map submesh index -> (scene object, lightmap offset, materials)."""
    sf = bundle.bundle.files[level]
    subs = {}
    mesh_sub_counts = Counter()
    for obj in sf.objects.values():
        if getattr(obj, "type", None) is None or obj.type.name != "MeshRenderer":
            continue
        try:
            t = obj.read_typetree()
        except Exception:
            continue
        si = t.get("m_StaticBatchInfo") or {}
        cnt = si.get("subMeshCount", 0)
        if cnt <= 0:
            continue
        lmo = t.get("m_LightmapTilingOffset") or {}
        key = (round(lmo.get("x", 1), 5), round(lmo.get("y", 1), 5),
               round(lmo.get("z", 0), 5), round(lmo.get("w", 0), 5))
        items = by_lmo.get(key)
        if not items:
            continue
        scene_obj = items[0][1]
        mr = scene_obj.get("meshrenderer") or {}
        mats = mr.get("materials") or []
        first = si.get("firstSubMesh", 0)
        # Track which combined mesh this renderer contributes to.
        meshfilter = next(
            (mf.read_typetree() for mf in sf.objects.values()
             if getattr(mf, "type", None) and mf.type.name == "MeshFilter"
             and mf.read_typetree().get("m_GameObject", {}).get("m_PathID") == t["m_GameObject"]["m_PathID"]),
            None,
        )
        mk = None
        if meshfilter:
            mk, _ = bundle.mesh_of(sf, meshfilter["m_Mesh"])
        for k in range(first, first + cnt):
            subs[k] = {
                "scene": scene_obj,
                "lmo": lmo,
                "materials": mats,
                "mat_slot": k - first,
                "mesh": mk,
                "lightmap_index": mr.get("lightmap_index", 65535),
            }
            if mk:
                mesh_sub_counts[mk] += 1
    return subs, mesh_sub_counts


def decode_mesh(obj):
    h = MeshHandler(obj.read())
    h.process()
    return h


def collect_room_geometry(bundle, tex, materials, scenes_dir, room, level, max_tris):
    """Collect real Unity geometry with UV0, material tint and baked lightmap UV1.

    Returns (verts, indices, used_textures, used_lightmaps) where each vertex is
    (pos[3], tint[3], u, v, texture_name, lm_u, lm_v, lm_index).
    """
    scene = json.loads((scenes_dir / (level + ".json")).read_text())
    objs = scene["objects"]
    world = world_matrices(scene)
    by_lmo = renderer_by_lmo(scene)
    subs, mesh_sub_counts = submesh_renderers(bundle, scene, level, by_lmo)

    combined = sorted(mesh_sub_counts.items(), key=lambda x: -bundle.mesh_info[x[0]]["tris"])
    # Unity's static-batch combined mesh is in world space; decide from the
    # scene's own renderer positions whether its Z axis needs mirroring to
    # match the exported level colliders (props already use world matrices).
    scene_z = statistics.median(world[i]["p"][2] for i, o in enumerate(objs)
                                if o.get("meshrenderer"))
    raw_z = []
    for mkey, _ in combined[:1]:
        raw_z.extend(v[2] for v in decode_mesh(bundle.meshes[mkey]).m_Vertices)
    mid_z = (min(raw_z) + max(raw_z)) / 2 if raw_z else 0.0
    mirror_z = abs(-mid_z - scene_z) + 2.0 < abs(mid_z - scene_z)

    verts = []       # (p, tint, u, v, tex, lm_u, lm_v, lm_idx)
    indices = []
    used_tris = 0
    used_textures = set()
    used_lightmaps = set()

    def choose_lightmap(lmidx, lmo, uv1):
        """Pick the UV1/LMO convention that actually lands in this room's lit atlas."""
        if not uv1:
            return (lmidx, lambda x: (0.999, 0.999))
        options = []
        indices = [lmidx] if lmidx is not None else [0]
        if 0 not in indices:
            indices.append(0)
        def formulas(luv):
            return [
                (luv[0] % 1.0, luv[1] % 1.0),
                ((luv[0] * lmo.get("x", 1.0) + lmo.get("z", 0.0)) % 1.0,
                 (luv[1] * lmo.get("y", 1.0) + lmo.get("w", 0.0)) % 1.0),
                ((luv[1] * lmo.get("y", 1.0) + lmo.get("w", 0.0)) % 1.0,
                 (luv[0] * lmo.get("x", 1.0) + lmo.get("z", 0.0)) % 1.0),
            ]
        for idx in indices:
            im = tex.get("Lightmap-%d_comp_light" % idx)
            if im is None:
                continue
            for fi in range(3):
                total = 0.0
                black = 0
                count = 0
                for luv in uv1[::3]:
                    u, v = formulas(luv)[fi]
                    x = min(im.width - 1, max(0, int(u * im.width)))
                    y = min(im.height - 1, max(0, int((1.0 - v) * im.height)))
                    r, g, b = im.getpixel((x, y))
                    lum = (r + g + b) / 3.0
                    total += lum
                    if lum < 12:
                        black += 1
                    count += 1
                if count:
                    mean = total / count
                    frac = black / count
                    # Prefer mappings that land in lit atlas regions; heavily
                    # black mappings mean the batch's UV1 cannot be matched.
                    options.append((mean - 120.0 * frac, mean, frac, idx, fi))
        if not options:
            return (None, lambda luv: (0.999, 0.999))
        _, mean, frac, idx, fi = max(options)
        if frac > 0.12:
            return (None, lambda luv: (0.999, 0.999))
        return (idx, lambda luv: formulas(luv)[fi])

    def add_vertex(p, tint, u, v, tname, lm_u, lm_v, lm_idx):
        verts.append((p, tint, u, v, tname, lm_u, lm_v, lm_idx))
        if tname:
            used_textures.add(tname)
        if lm_idx is not None:
            used_lightmaps.add(lm_idx)
        return len(verts) - 1

    # 1. Static batch meshes (vertices already baked into world space).
    for mkey, count in combined:
        if used_tris >= max_tris or count < 2:
            continue
        h = decode_mesh(bundle.meshes[mkey])
        mvs, uv0, uv1, ib = h.m_Vertices, h.m_UV0, h.m_UV1, h.m_IndexBuffer
        if not mvs or not ib:
            continue
        sm = bundle.mesh_info[mkey]["submeshes"]
        for k, ssm in enumerate(sm):
            if used_tris >= max_tris:
                break
            info_k = subs.get(k)
            if not info_k or info_k["mesh"] != mkey:
                continue
            mats = info_k["materials"] or [{}]
            slot = min(info_k["mat_slot"], len(mats) - 1)
            m = mats[slot]
            mi = materials.info(m.get("material"))
            tname = m.get("texture") or mi["tex"]
            tint = mi["color"]
            sx, sy = mi["scale"]
            ox, oy = mi["offset"]
            lmo = info_k["lmo"]
            lmidx = info_k["lightmap_index"]
            fb = ssm["firstByte"] // (2 if h.m_Use16BitIndices else 4)
            n = min(ssm["indexCount"] // 3, max_tris - used_tris)
            base = len(verts)
            sub_uv1 = (uv1[ssm["firstVertex"]:ssm["firstVertex"] + ssm["vertexCount"]]
                       if uv1 else None)
            lm_idx, lm_fn = choose_lightmap(lmidx, lmo, sub_uv1)
            for vi in range(ssm["firstVertex"], ssm["firstVertex"] + ssm["vertexCount"]):
                p = mvs[vi]
                uv = uv0[vi] if uv0 and vi < len(uv0) else (0.0, 0.0)
                luv = uv1[vi] if uv1 and vi < len(uv1) else (0.0, 0.0)
                lm_u, lm_v = lm_fn(luv)
                wp = [p[0], p[1], -p[2] if mirror_z else p[2]]
                add_vertex(wp, tint,
                           uv[0] * sx + ox, uv[1] * sy + oy,
                           tname, lm_u, lm_v, lm_idx)
            for t in range(n):
                ids = (ib[fb + 3 * t], ib[fb + 3 * t + 1], ib[fb + 3 * t + 2])
                indices.extend([base + id - ssm["firstVertex"] for id in ids])
            used_tris += n

    # 2. Characteristic non-batched props (scoreboards, lights, balls, goals, ...).
    prop_candidates = []
    for i, o in enumerate(objs):
        mf = o.get("meshfilter")
        mr = o.get("meshrenderer")
        if not mf or not mr or not mf.get("mesh"):
            continue
        nm = mf["mesh"]
        if nm in [bundle.mesh_info[k]["name"] for k, _ in combined]:
            continue
        if "LOD1" in nm or "LOD2" in nm or "Cutout" in nm or "CloudPlane" in nm:
            continue
        key = next((k for k, info in bundle.mesh_info.items() if info["name"] == nm), None)
        if not key or bundle.mesh_info[key]["tris"] > MAX_PROP_TRIANGLES:
            continue
        prop_candidates.append((bundle.mesh_info[key]["tris"], i, key, o, mr))
    prop_candidates.sort(key=lambda x: x[0])
    chosen = []
    used_names = set()
    for tris, i, key, o, mr in prop_candidates:
        if len(chosen) >= MAX_PROPS or used_tris >= max_tris:
            break
        nm = bundle.mesh_info[key]["name"]
        if nm in used_names:
            continue
        used_names.add(nm)
        chosen.append((i, key, o, mr))
    for i, key, o, mr in chosen:
        h = decode_mesh(bundle.meshes[key])
        mvs, uv0, ib = h.m_Vertices, h.m_UV0, h.m_IndexBuffer
        if not mvs or not ib:
            continue
        n = len(ib) // 3
        if n > max_tris - used_tris:
            continue
        w = world[i]
        q, sc, p = w["q"], w["s"], w["p"]
        mats = mr.get("materials") or [{}]
        m = mats[0]
        mi = materials.info(m.get("material"))
        tname = m.get("texture") or mi["tex"]
        tint = mi["color"]
        sx, sy = mi["scale"]
        ox, oy = mi["offset"]
        base = len(verts)
        for vi, v in enumerate(mvs):
            lv = [v[0] * sc[0], v[1] * sc[1], v[2] * sc[2]]
            r = qrot(q, lv)
            wp = [p[c] + r[c] for c in range(3)]
            uv = uv0[vi] if uv0 and vi < len(uv0) else (0.0, 0.0)
            add_vertex(wp, tint,
                       uv[0] * sx + ox, uv[1] * sy + oy,
                       tname, 0.999, 0.999, None)
        indices.extend(base + idx for idx in ib[: n * 3])
        used_tris += n

    return verts, indices, used_textures, used_lightmaps


UV_SCALE = 1000.0  # uint16 local UV quantization (supports tiling up to 65x)
LM_SCALE = 65535.0


def pack_geometry(verts, indices, rects, lm_rects):
    """Quantize textured/lightmapped vertices into compact base64 chunk arrays."""
    chunks = []
    nverts = len(verts)
    tex_names = sorted(rects.keys())
    tex_slot = {name: i for i, name in enumerate(tex_names)}
    step = MAX_VERTS_PER_CHUNK - 2
    for off in range(0, nverts, step):
        end = min(nverts, off + step)
        pbuf = bytearray()
        cbuf = bytearray()
        ubuf = bytearray()
        mbuf = bytearray()
        lbuf = bytearray()
        chunk_rects = []
        rect_slot = {}
        for vi in range(off, end):
            p, tint, u, v, tname, lm_u, lm_v, lm_idx = verts[vi]
            for val in (p[0], p[1], p[2]):
                q = int(round(max(-600.0, min(600.0, val)) * POS_SCALE))
                pbuf.extend(struct.pack("<h", q))
            for val in tint:
                cbuf.append(int(round(max(0.0, min(1.0, val)) * 255)))
            for val in (u, v):
                ubuf.extend(struct.pack("<H", int(round(max(0.0, min(65.0, val)) * UV_SCALE))))
            slot = tex_slot.get(tname, 0)
            if slot not in rect_slot:
                rect_slot[slot] = len(chunk_rects)
                chunk_rects.append(rects[tex_names[slot]])
            mbuf.append(rect_slot[slot])
            lr = lm_rects.get(str(lm_idx)) if lm_idx is not None else None
            if lr:
                au = lr[0] + (lm_u % 1.0) * lr[2]
                av = lr[1] + (lm_v % 1.0) * lr[3]
            else:
                au, av = 0.999, 0.999
            for val in (au, av):
                lbuf.extend(struct.pack("<H", int(round(max(0.0, min(1.0, val)) * LM_SCALE))))
        ibuf = bytearray()
        for t in range(0, len(indices), 3):
            a, b, c = indices[t], indices[t + 1], indices[t + 2]
            if off <= a < end and off <= b < end and off <= c < end:
                ibuf.extend(struct.pack("<HHH", a - off, b - off, c - off))
        if ibuf:
            chunks.append({
                "p": base64.b64encode(bytes(pbuf)).decode("ascii"),
                "c": base64.b64encode(bytes(cbuf)).decode("ascii"),
                "u": base64.b64encode(bytes(ubuf)).decode("ascii"),
                "m": base64.b64encode(bytes(mbuf)).decode("ascii"),
                "l": base64.b64encode(bytes(lbuf)).decode("ascii"),
                "rects": chunk_rects,
                "i": base64.b64encode(bytes(ibuf)).decode("ascii"),
            })
    return chunks


def convert_audio(bundle, out_dir):
    """Transcode selected AudioClips from Unity's m4a/AAC to compact mono MP3."""
    clips = {}
    for obj in bundle.env.objects:
        if obj.type.name == "AudioClip":
            try:
                name = obj.read_typetree().get("m_Name") or ""
                if name in AUDIO_CLIPS and name not in clips:
                    samples = obj.read().samples or {}
                    if samples:
                        clips[name] = next(iter(samples.values()))
            except Exception:
                continue
    audio = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, raw in sorted(clips.items()):
        try:
            import io
            src = av.open(io.BytesIO(raw))
            dst = av.open(str(out_dir / (safe_name(name) + ".mp3")), "w", format="mp3")
            stream = dst.add_stream("libmp3lame", rate=16000, layout="mono")
            stream.bit_rate = 24000
            resampler = av.audio.resampler.AudioResampler(
                format="fltp", layout="mono", rate=16000
            )
            limit = 12.0  # trim long music / ambience loops so the pack stays compact
            for frame in src.decode(audio=0):
                if frame.time is not None and frame.time > limit:
                    break
                for f in resampler.resample(frame):
                    for pkt in stream.encode(f):
                        dst.mux(pkt)
            for f in resampler.resample(None):
                for pkt in stream.encode(f):
                    dst.mux(pkt)
            for pkt in stream.encode():
                dst.mux(pkt)
            dst.close()
            src.close()
            audio[name] = base64.b64encode((out_dir / (safe_name(name) + ".mp3")).read_bytes()).decode("ascii")
        except Exception as e:
            print("audio skip", name, e, file=sys.stderr)
    return audio


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--export", required=True, type=Path)
    ap.add_argument("--out", default=Path("assets"), type=Path)
    ap.add_argument("--audio", action="store_true", help="also transcode AudioClips")
    ap.add_argument("--only-audio", action="store_true", help="skip geometry, only transcode AudioClips")
    args = ap.parse_args()

    scenes_dir = args.export / "scenes"
    texdir = args.export / "textures"
    args.out.mkdir(parents=True, exist_ok=True)

    bundle = Bundle(args.bundle)
    tex = TextureCache(texdir)
    materials = MaterialCache(bundle)
    manifest = {"rooms": {}, "source": "Rec Room Unity 2017.4.40f1 data.unity3d",
                "posScale": POS_SCALE, "uvScale": UV_SCALE, "materials": len(materials.by_name)}

    manifest_path = args.out / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())

    for room, level in ([] if args.only_audio else sorted(ROOMS.items())):
        scene = json.loads((scenes_dir / (level + ".json")).read_text())
        render = (scene.get("settings") or {}).get("render") or {}
        skybox = render.get("skybox") or {}
        colors = {c["key"]: c["value"] for c in skybox.get("colors") or []}
        sky = colors.get("_SkyTint", [0.4, 0.4, 0.4])[:3]
        ground = colors.get("_GroundColor", [0.27, 0.16, 0.07])[:3]
        fog = render.get("fog_color", [1.0, 0.86, 0.62])[:3]
        exposure = {f["key"]: f["value"] for f in skybox.get("floats") or []}.get("_Exposure", 1.0)
        sky_col = [min(1.0, x * exposure * 0.55 + g * 0.3) for x, g in zip(sky, ground)]

        max_tris = MAX_TRIANGLES.get(room, DEFAULT_MAX_TRIANGLES)
        verts, indices, used_tex, used_lm = collect_room_geometry(
            bundle, tex, materials, scenes_dir, room, level, max_tris)
        diffuse = Atlas(texdir, 1024)
        diffuse.build(used_tex, max_cell=256)
        lightmap = Atlas(texdir, 1024)
        lightmap.build(
            sorted(str(i) for i in used_lm),
            max_cell=512,
            load_fn=lambda key: tex.get("Lightmap-%s_comp_light" % key) or tex.get("Lightmap-0_comp_light"),
        )
        chunks = pack_geometry(verts, indices, diffuse.rects, lightmap.rects)
        payload = {
            "sky": [round(x, 4) for x in sky_col],
            "fog": [round(x, 4) for x in fog],
            "fogEnd": render.get("linear_fog_end", 300),
            "atlas": diffuse.jpeg(),
            "lightmap": lightmap.jpeg(),
            "chunks": chunks,
        }
        (args.out / (room + ".json")).write_text(json.dumps(payload, separators=(",", ":")))
        manifest["rooms"][room] = {
            "level": level,
            "sky": payload["sky"],
            "fog": payload["fog"],
            "tris": len(indices) // 3,
            "verts": len(verts),
            "file": room + ".json",
        }
        print(f"{room:12s} {level:7s} verts={len(verts):7d} tris={len(indices)//3:7d} "
              f"bytes={(args.out / (room + '.json')).stat().st_size:8d}", flush=True)

    if args.audio:
        audio = convert_audio(bundle, args.out / "audio")
        (args.out / "audio.json").write_text(json.dumps(audio, separators=(",", ":")))
        print("audio clips", len(audio), "bytes", (args.out / "audio.json").stat().st_size, flush=True)
        manifest["audio"] = "audio.json"

    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print("total room bytes", sum((args.out / m["file"]).stat().st_size for m in manifest["rooms"].values()))


if __name__ == "__main__":
    main()
