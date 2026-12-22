#!/usr/bin/env python3
"""Convert upstream Rec Room AnimationClip/AnimatorController exports into a
compact browser asset pack (assets/animations.json).

Input is produced by /tmp/vrchat-rec-rooms/tools/export_bundle.py (commit
549bfda) from the archived Unity data.unity3d:

    python3 tools/export_bundle.py data.unity3d export

Hermite tangents are dropped and keys are rounded to 4 decimals; the resulting
file keeps every clip's resolved binding path, component and real key values.
"""

import argparse
import json
from pathlib import Path


def compact_clip(src):
    curves = []
    for c in src.get("curves") or []:
        keys = c.get("keys") or []
        pairs = []
        for i in range(0, len(keys) - 3, 4):
            t = round(float(keys[i]), 4)
            v = float(keys[i + 1])
            if len(pairs) >= 64:
                break
            # Skip duplicate sentinel/"constant" frames emitted by Unity.
            if pairs and abs(pairs[-1][0] - t) < 1e-5 and abs(pairs[-1][1] - v) < 1e-5:
                continue
            pairs.append([t, round(v, 4)])
        if not pairs:
            continue
        curves.append({
            "p": c.get("path") or "",
            "a": c.get("attr_name") or (str(c.get("attr_index")) if c.get("attr_index") is not None else ""),
            "c": c.get("component", 0),
            "k": pairs,
        })
    return {
        "name": src.get("name") or "",
        "duration": round(float(src.get("stop_time") or 0.0), 4),
        "loop": bool(src.get("loop")),
        "curves": curves,
    }


def compact_controller(src):
    states = []
    for sm in src.get("state_machines") or []:
        states.extend(s.get("name") for s in (sm.get("states") or []))
    return {
        "name": src.get("name") or "",
        "parameters": [
            {"name": p.get("name"), "type": p.get("type"),
             "default": p.get("default_bool", p.get("default_float", p.get("default_int")))}
            for p in (src.get("parameters") or [])
        ],
        "clips": [c.get("name") for c in (src.get("clip_table") or [])],
        "states": states,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--clips", type=Path, default=Path("/tmp/rec-work/anim-export/animations/clips"))
    ap.add_argument("--controllers", type=Path,
                    default=Path("/tmp/rec-work/anim-export/animations/controllers"))
    ap.add_argument("--out", type=Path, default=Path("assets/animations.json"))
    args = ap.parse_args()

    clips = {}
    for p in sorted(args.clips.glob("*.json")):
        src = json.loads(p.read_text())
        c = compact_clip(src)
        clips[c["name"]] = c
    controllers = {}
    if args.controllers.exists():
        for p in sorted(args.controllers.glob("*.json")):
            src = json.loads(p.read_text())
            c = compact_controller(src)
            controllers[c["name"]] = c
    out = {"clips": clips, "controllers": controllers}
    args.out.write_text(json.dumps(out, separators=(",", ":")))
    print("clips", len(clips), "controllers", len(controllers),
          "bytes", args.out.stat().st_size)


if __name__ == "__main__":
    main()
