"""Roblox-adapter foley mapper converting stud coordinates/distances to metric ``audio_tools.cues``.

Isolates ``roblox_adapter/stages/setinfo.py`` behind the adapter boundary and converts
stud distance (``* 0.28`` m/stud) into ``metric_distance_gain()``.
"""

from __future__ import annotations

import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_SETINFO_DIR = os.path.join(_ROOT, "roblox_adapter", "stages")
if _SETINFO_DIR not in sys.path:
    sys.path.append(_SETINFO_DIR)
import setinfo  # noqa: E402

from audio_tools.cues import metric_distance_gain  # noqa: E402

STUD_TO_METRE = 0.28
REF_DIST_M = 9.0 * STUD_TO_METRE  # 2.52 m metric equivalent of legacy 9-stud reference distance
STEP_GAIN = {"walk": 0.14, "carry": 0.14, "stagger": 0.16, "run": 0.22, "scurry": 0.11}
EXTRA = 0.4


def _frame(bake, t):
    fps = bake["fps"]
    i = max(0, min(len(bake["frames"]) - 1, int(round(t * fps))))
    return bake["frames"][i]


def _att(fr, actor):
    st = fr["actors"].get(actor)
    if not st or not st.get("vis", True):
        return 0.0, None
    loc = st["loc"]
    c = fr["cam"]["pos"]
    dist_m = math.dist(loc, c) * STUD_TO_METRE
    return metric_distance_gain(dist_m, ref_dist_m=REF_DIST_M, floor_gain=0.15), loc


def segment(bake, base, set_name, prev_set=None):
    fx = []
    dur = len(bake["frames"]) / bake["fps"]
    for e in bake.get("events", []):
        t = e["t"]
        if t < 0 or t >= dur:
            continue
        fr = _frame(bake, t)
        a, loc = _att(fr, e["actor"])
        if not a:
            continue
        g = a * (EXTRA if e["actor"].startswith("x") and e["actor"][1:].isdigit() else 1.0)
        surf = setinfo.surface(set_name, loc[0], loc[1])
        T = round(base + t, 3)
        n = e["name"]
        if n == "step":
            gg = STEP_GAIN.get(e.get("gait", "walk"), 0.2) * g
            if gg >= 0.04:
                fx.append([T, "step_" + surf, round(gg, 3)])
        elif n == "impact":
            if e.get("what") == "butt":
                fx.append([T, "hit_soft_light", round(0.5 * g, 3)])
            else:
                fx.append([T, "bodyfall", round(0.85 * g, 3)])
                fx.append([T, "punch_light", round(0.25 * g, 3)])
        elif n == "flop":
            fx.append([T, "hit_soft_light", round(0.3 * g, 3)])
        elif n in ("hit", "up", "sit"):
            fx.append([T, "cloth", round(0.35 * g, 3)])
        elif n == "takeoff":
            fx.append([T, "cloth", round(0.3 * g, 3)])
        elif n == "land":
            fx.append([T, "step_" + surf, round(0.35 * g * e.get("heavy", 1.0), 3)])
            fx.append([T, "hit_soft_light", round(0.35 * g * e.get("heavy", 1.0), 3)])
    if prev_set is not None and _place(prev_set) != _place(set_name):
        fx.append([round(base, 3), "whoosh", 0.2])
    info = setinfo.get(set_name)
    amb = None
    if info.get("ambience"):
        name, db = info["ambience"]
        amb = [round(base, 3), round(base + dur, 3), name, db]
    return fx, amb


def _place(set_name):
    return set_name[:-6] if set_name.endswith("_night") else set_name
