"""Roblox domain adapter isolating R6/R15 assets, importers, units, CLI helpers, and Town story loading."""

from __future__ import annotations

import copy
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Sequence

from studio_core.io import read_json_strict
from studio_core.types import parse_fps

ADAPTER_NAME = "roblox_adapter"
DEFAULT_STUD_TO_METRE = 0.28

ADAPTER_ROOT = Path(__file__).resolve().parent
ROOT = ADAPTER_ROOT.parent
AVATARS_DIR = ADAPTER_ROOT / "avatars"
AVATARS_CLASSIC_DIR = ADAPTER_ROOT / "avatars_classic"
BLENDER_DIR = ADAPTER_ROOT / "blender"
CAST_PICTURE_SCRIPT = ADAPTER_ROOT / "tools" / "cast_picture.py"

_UNSET = object()


def studs_to_metres(studs: float, scale: float = DEFAULT_STUD_TO_METRE) -> float:
    return float(studs) * float(scale)


def metres_to_studs(metres: float, scale: float = DEFAULT_STUD_TO_METRE) -> float:
    if scale <= 0:
        raise ValueError("scale must be positive")
    return float(metres) / float(scale)


def story_module() -> Any:
    """Load bounce/tools/plan_story.py strictly behind the adapter boundary."""
    tools_dir = str(ROOT / "bounce" / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import plan_story as mod

    return mod


def load_plan(
    clip_dir: Path | str,
    doc: dict[str, Any] | None = None,
    fps: Any = None,
    timings: Any = _UNSET,
    time_beats: bool = True,
) -> Any:
    """Construct a bounce Plan instance via its standard initializer."""
    mod = story_module()
    raw_fps = 24 if fps is None else fps
    fps_val = parse_fps(raw_fps)
    fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()
    return mod.Plan(
        str(clip_dir),
        fps=fps_out,
        doc=doc,
        timings=timings,
        time_beats=time_beats,
    )


def _apply_reference_paths(scene: Any, beat: dict[str, Any]) -> None:
    """Apply optional frame-clock aligned reference_path overrides generically across props/creatures."""
    entries: list[dict[str, Any]] = []
    for key in ("props", "creatures", "turkeys"):
        for item in beat.get(key, ()):
            if isinstance(item, dict) and item.get("reference_path"):
                entries.append(item)
    if not entries:
        return
    by_name: dict[str, dict[str, Any]] = {}
    for prop in scene.props:
        pname = prop.get("name") or prop.get("id")
        if pname:
            by_name[str(pname)] = prop
    for idx, definition in enumerate(entries):
        did = definition.get("id") or definition.get("name")
        target = by_name.get(str(did)) if did else None
        if target is None and idx < len(scene.props):
            # Preserve positional pairing for legacy entries without explicit prop name matching.
            candidates = [p for p in scene.props if p.get("path") is not None]
            if idx < len(candidates):
                target = candidates[idx]
        if target is not None:
            target["path"] = [tuple(key) for key in definition["reference_path"]]
            first = target["path"][0]
            if len(first) >= 5:
                target["pos"] = (first[1], first[2], first[4])


def load_clip(d: Path | str, document: dict[str, Any] | None = None) -> tuple[Any, Any, Any, Any]:
    """Frame-locked reference clip adapter using Plan.__init__ and generic prop/creature path overrides."""
    mod = story_module()
    doc = read_json_strict(Path(d) / "reference_plan.json") if document is None else document
    fps_val = parse_fps(doc.get("fps", 30))
    fps_f = fps_val.to_float()
    fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()

    plan_doc = copy.deepcopy(doc)
    for b in plan_doc["beats"]:
        b["_t0"] = b["start_frame"] / fps_f
        b["_t1"] = b["end_frame"] / fps_f
        b["_wt"] = []
        b.setdefault("text", "")
        b.setdefault("life", [0, 0])

    plan = load_plan(d, doc=plan_doc, fps=fps_out, timings=None, time_beats=False)
    plan.duration = doc["total_frames"] / fps_f

    if any("display_tracks" in prop for beat in doc["beats"] for prop in beat.get("props", ())):
        from fabrication_engine.displays import validate_plan

        validate_plan(doc, {"total_frames": doc["total_frames"]})

    def build(index: int | None = None) -> Any:
        i = int(os.environ.get("SEG", "0")) if index is None else index
        b = copy.deepcopy(plan.p["beats"][i])
        previous = plan.p["beats"][i]
        plan.p["beats"][i] = b
        original = b["shots"]
        original_cast = plan.p["cast"]
        plan.p["cast"] = {
            **original_cast,
            **{
                role: plan.p["characters"][role]["wardrobe"][variant]
                for role, variant in b.get("wardrobe", {}).items()
            },
        }
        b["shots"] = [dict(at=0, on={"x": 0, "y": 0}, size="wide", height="high", move="hold", amount=0)]
        try:
            scene = mod.build_beat(plan, i)
        finally:
            b["shots"] = original
            plan.p["beats"][i] = previous
            plan.p["cast"] = original_cast

        scene.cuts = []
        scene.actors = [a for a in scene.actors if not a.name.startswith("_spot")]
        actors = {a.name: a for a in scene.actors}
        _apply_reference_paths(scene, b)

        for key in b.get("actor_keys", ()):
            a = actors[key["who"]]
            if key.get("exact"):
                for ch in key["values"]:
                    a.spring[ch] = None
            a.key(key["at"], key["values"], key.get("ease", "linear"))

        for sh in b["shots"]:
            def resolve(n: Any) -> Any:
                if isinstance(n, dict):
                    return dict(pos=n["pos"], size=n["size"], yaw=n.get("yaw", 0))
                if n.startswith("prop:"):
                    name = n[5:]
                    for prop in scene.props:
                        if name in (prop.get("name"), prop.get("prop")):
                            return dict(pos=prop["pos"], size=prop["size"], yaw=prop.get("yaw", 0))
                    raise ValueError(f"Unknown camera prop {name}")
                return actors[n]

            on = sh["on"]
            subject = [resolve(x) for x in on] if isinstance(on, list) else resolve(on)
            if "keys" in sh:
                keys = sh["keys"]
                init = keys[0]["values"]
                c = scene.cut(sh["at"], **init)
                subs = subject if isinstance(subject, list) else [subject]
                c.key(sh["at"], ease="linear", **init)
                c.info = dict(
                    t=sh["at"],
                    kind="reference_keyframes",
                    subjects=[s for s in subs if hasattr(s, "bounds")],
                    frame=init,
                    fg=None,
                )
                for k in keys[1:]:
                    c.key(sh["at"] + k["at"], ease=k.get("ease", "linear"), **k["values"])
            else:
                opts = {k: v for k, v in sh.items() if k not in ("at", "on", "keys")}
                opts.setdefault("move", "hold")
                opts.setdefault("drift", 0)
                opts.setdefault("amount", 0)
                mod.C.shot(scene, sh["at"], subject, **opts)
        return scene

    return plan.fps, plan.segments(), lambda a, b: mod.frames_of(a, b, plan.fps), build


def build_script_beats(d: Path | str, plan_doc: dict[str, Any], ctx: dict[str, Any]) -> Any:
    """Build a callable(beat_index) -> Scene for script-mode atelier native_bake via Plan.__init__."""
    mod = story_module()
    proj = Path(d)
    tp = proj / "timings.json"
    timings = read_json_strict(tp) if tp.is_file() else None
    fps = ctx["clock"]["fps"]
    p = load_plan(proj, doc=copy.deepcopy(plan_doc), fps=fps, timings=timings, time_beats=True)
    return lambda i: mod.build_beat(p, i)


def import_rbxm(path: Path | str) -> Any:
    from .rbx import rbxm

    return rbxm.load(Path(path).read_bytes())


def import_rbxlx(path: Path | str) -> Any:
    from .rbx import rbxm

    return rbxm.load(Path(path).read_bytes())


def import_classic_face(path: Path | str) -> Any:
    from PIL import Image

    return Image.open(Path(path)).convert("RGBA")


def cli_build_avatar(argv: Sequence[str]) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(ADAPTER_ROOT / "build_avatar.py"), *argv],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"build-avatar failed (exit {proc.returncode}): {proc.stderr or proc.stdout}")
    return {"stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


def cli_new_character(argv: Sequence[str]) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(ADAPTER_ROOT / "new_character.py"), *argv],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"new-character failed (exit {proc.returncode}): {proc.stderr or proc.stdout}")
    return {"stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


def _inventory_provider(_root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for ns, base in (("rbx_avatar", AVATARS_DIR), ("rbx_avatar", AVATARS_CLASSIC_DIR)):
        if not base.is_dir():
            continue
        for p in sorted(base.glob("*.json")):
            if p.name == "picks.json":
                continue
            rows.append({"kind": ns, "id": p.stem, "spec_path": str(p.relative_to(ROOT)), "adapter": ADAPTER_NAME})
    return rows


def _paint_atlas(*args: Any, **kwargs: Any) -> Any:
    from .rbx.outfit import paint_atlas

    return paint_atlas(*args, **kwargs)


def _build_atlas(*args: Any, **kwargs: Any) -> Any:
    from .rbx.composite import build_atlas

    return build_atlas(*args, **kwargs)


class StoryAdapter:
    """Adapter interface injected into production_engine.inventory.ADAPTER_REGISTRY."""

    def story_module(self) -> Any:
        return story_module()

    def load_plan(self, clip_dir: Path | str, doc: dict[str, Any] | None = None, fps: Any = None, timings: Any = _UNSET, time_beats: bool = True) -> Any:
        return load_plan(clip_dir, doc=doc, fps=fps, timings=timings, time_beats=time_beats)

    def load_clip(self, d: Path | str, document: dict[str, Any] | None = None) -> tuple[Any, Any, Any, Any]:
        return load_clip(d, document=document)

    def build_script_beats(self, d: Path | str, plan_doc: dict[str, Any], ctx: dict[str, Any]) -> Any:
        return build_script_beats(d, plan_doc, ctx)


def _legacy_library() -> Any:
    from .worlds import library

    return library


def register_adapter(registry: Any) -> Any:
    from production_engine.inventory import AdapterHandle

    handle = AdapterHandle(
        name=ADAPTER_NAME,
        namespaces=("rbx_rig", "rbx_avatar", "rbx_prop"),
        importers={
            "rbxm": import_rbxm,
            "rbxlx": import_rbxlx,
            "classic_face": import_classic_face,
        },
        unit_converters={
            "studs_to_metres": studs_to_metres,
            "metres_to_studs": metres_to_studs,
        },
        cli_commands={
            "build-avatar": cli_build_avatar,
            "new-character": cli_new_character,
        },
        story_loader=StoryAdapter(),
        inventory_provider=_inventory_provider,
        hooks={
            "legacy_library": _legacy_library,
            "paint_atlas": _paint_atlas,
            "build_atlas": _build_atlas,
            "avatars_dir": lambda: AVATARS_DIR,
            "avatars_classic_dir": lambda: AVATARS_CLASSIC_DIR,
            "blender_dir": lambda: BLENDER_DIR,
            "cast_picture_script": lambda: CAST_PICTURE_SCRIPT,
            "hand_items": lambda: set(story_module().propinfo.HAND),
            "native_poses": lambda: set(story_module().A.POSES),
            "sets_map": lambda: dict(story_module().setinfo.SETS),
            "anim_channels": lambda: {f"{g}.{ch}" for g, cs in story_module().anim.CHANNELS.items() for ch in cs},
            "build_script_beats": build_script_beats,
        },
    )
    return registry.register(handle)


def ensure_registered(registry: Any = None) -> Any:
    from production_engine.inventory import ADAPTER_REGISTRY

    reg = ADAPTER_REGISTRY if registry is None else registry
    existing = reg.get(ADAPTER_NAME)
    if existing is not None:
        return existing
    return register_adapter(reg)
