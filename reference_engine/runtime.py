"""Adapter-neutral scene plan loader and optional story backend delegation.

Replaces legacy uninitialized Plan bypasses, sys.path story hijacks, and species-specific overrides.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from studio_core.types import RationalFPS, parse_fps

from .common import read


@dataclass
class ScenePlan:
    """Adapter-neutral frame-locked plan representation using RationalFPS."""

    clip: str
    doc: dict[str, Any]
    fps: RationalFPS
    beats: list[dict[str, Any]]

    @property
    def frame_count(self) -> int:
        if "total_frames" in self.doc:
            return int(self.doc["total_frames"])
        if "duration_frames" in self.doc:
            return int(self.doc["duration_frames"])
        if self.beats and "end_frame" in self.beats[-1]:
            return int(self.beats[-1]["end_frame"]) - int(self.beats[0].get("start_frame", 0))
        return 0

    def segments(self) -> list[tuple[str, float, float, int, int]]:
        fps_f = self.fps.to_float()
        rows: list[tuple[str, float, float, int, int]] = []
        cursor = 0
        for idx, b in enumerate(self.beats):
            sid = str(b.get("shot_id") or f"s{idx:03d}")
            a = int(b.get("start_frame", cursor))
            z = int(b.get("end_frame", a + int(b.get("frames", 0))))
            rows.append((sid, a / fps_f, z / fps_f, a, z))
            cursor = z
        return rows

    def frames_of(self, t0: float, t1: float) -> tuple[int, int]:
        fps_f = self.fps.to_float()
        return round(float(t0) * fps_f), round(float(t1) * fps_f)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip": self.clip,
            "fps": self.fps.as_str(),
            "frame_count": self.frame_count,
            "beats": list(self.beats),
        }


def load_scene_plan(d: Path | str, document: dict[str, Any] | None = None) -> ScenePlan:
    """Load an adapter-neutral ScenePlan without importing roblox_adapter or plan_story."""
    proj = Path(d)
    if document is None:
        ref_plan = proj / "reference_plan.json"
        plan_file = ref_plan if ref_plan.is_file() else (proj / "plan.json")
        doc = read(plan_file)
    else:
        doc = document
    fps_val = parse_fps(doc.get("fps", 24))
    beats = list(doc.get("beats", []))
    return ScenePlan(clip=str(proj), doc=doc, fps=fps_val, beats=beats)


def get_story_adapter() -> Any | None:
    """Return the active optional story adapter from ADAPTER_REGISTRY, or None."""
    from production_engine.inventory import ADAPTER_REGISTRY

    return ADAPTER_REGISTRY.get_story_loader()


def require_story_backend() -> Any:
    """Return the active adapter's story module; raise clearly if no adapter is enabled."""
    adapter = get_story_adapter()
    if adapter is None:
        raise RuntimeError(
            "No story backend adapter is registered. Enable an adapter via STUDIO_ADAPTERS='roblox_adapter'"
        )
    return adapter.story_module()


def load_clip(d: Path | str, document: dict[str, Any] | None = None) -> tuple[Any, Any, Any, Any]:
    """Delegate clip loading to the active adapter when registered; otherwise return native ScenePlan."""
    adapter = get_story_adapter()
    if adapter is not None:
        return adapter.load_clip(d, document=document)
    sp = load_scene_plan(d, document=document)
    fps_out: int | str = sp.fps.num if sp.fps.den == 1 else sp.fps.as_str()
    return fps_out, sp.segments(), sp.frames_of, (lambda index=0: sp.beats[int(index)])
