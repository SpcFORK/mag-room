#!/usr/bin/env python3
"""Dump Unity Terrain heightmaps, which the source repo's export_bundle.py skips.

Usage: terrain_dump.py data.unity3d OUT_DIR   ->  OUT_DIR/levelNN.json
The only non-Magnolia step: it needs UnityPy to read the binary bundle.
"""
import json
import sys
from pathlib import Path

import UnityPy

SAMPLES = 129  # downsampled grid edge; source heightmaps are 513x513


def world_position(transform):
    x = y = z = 0.0
    while transform is not None:
        p = transform.m_LocalPosition
        x, y, z = x + p.x, y + p.y, z + p.z
        father = transform.m_Father
        transform = father.read() if father.path_id else None
    return x, y, z


def main(bundle, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    env = UnityPy.load(bundle)
    for name, sf in env.file.files.items():
        if not name.startswith("level"):
            continue
        for obj in sf.objects.values():
            if obj.type.name != "Terrain":
                continue
            terrain = obj.read()
            hm = terrain.m_TerrainData.read().m_Heightmap
            go = terrain.m_GameObject.read()
            transform = next(
                c for c in (getattr(e, "component", e) for e in go.m_Component)
                if c.type.name == "Transform"
            ).read()
            res = getattr(hm, "m_Resolution", None) or hm.m_Width
            step = (res - 1) // (SAMPLES - 1)
            x, y, z = world_position(transform)
            # Unity stores heights x-major; write them as h[z * n + x]
            heights = [
                round(y + hm.m_Heights[i * step * res + j * step] / 32766.0 * hm.m_Scale.y, 2)
                for j in range(SAMPLES) for i in range(SAMPLES)
            ]
            (out / f"{name}.json").write_text(json.dumps({
                "x": round(x, 3), "z": round(z, 3), "n": SAMPLES,
                "cell": hm.m_Scale.x * step, "h": heights,
            }, separators=(",", ":")))
            print(name, "terrain", min(heights), max(heights))


if __name__ == "__main__":
    main(*sys.argv[1:3])
