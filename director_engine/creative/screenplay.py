"""Optional Fountain / plain-text slugline / JSON screenplay parser.

Lazy-imported only when requested. Emits a provisional ``ProductionIntent``
without imposing external dependencies or network access.
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

from .breakdown import ProductionIntent

_SLUG_RE = re.compile(
    r"^\s*(INT\.?\s*/\s*EXT\.?|I/E\.?|INT\.|EXT\.)\s+(.+?)(?:\s*-\s*([A-Za-z0-9 ]+))?(?:\s*#\s*([A-Za-z0-9.-]+)\s*#)?\s*$",
    re.I,
)
_CHAR_RE = re.compile(r"^[A-Z][A-Z0-9_ '.-]{0,40}(?:\s*\([^)]*\))?$")
_TRANSITION_RE = re.compile(r"^(?:FADE IN:|FADE OUT\.?|CUT TO:|SMASH CUT TO:|MATCH CUT TO:|DISSOLVE TO:|WIPE TO:|IRIS OUT\.?|BLACK\.?)$", re.I)
_NOTE_RE = re.compile(r"\[\[.*?\]\]")


@dataclasses.dataclass(frozen=True)
class ScreenplayScene:
    scene_id: str
    heading_prefix: str
    location: str
    time_of_day: str
    cast: tuple[str, ...]
    action_blocks: tuple[str, ...]
    dialogue_lines: tuple[dict[str, str], ...]
    prop_cues: tuple[str, ...]
    wardrobe_cues: tuple[str, ...]
    estimated_duration_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "heading_prefix": self.heading_prefix,
            "location": self.location,
            "time_of_day": self.time_of_day,
            "cast": list(self.cast),
            "action_blocks": list(self.action_blocks),
            "dialogue_lines": [dict(d) for d in self.dialogue_lines],
            "prop_cues": list(self.prop_cues),
            "wardrobe_cues": list(self.wardrobe_cues),
            "estimated_duration_s": round(self.estimated_duration_s, 3),
        }


@dataclasses.dataclass(frozen=True)
class ScreenplayBreakdown:
    scenes: tuple[ScreenplayScene, ...]
    total_runtime_s: float
    provisional_intent: ProductionIntent
    format_detected: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "studio-screenplay-breakdown/v1",
            "format_detected": self.format_detected,
            "total_runtime_s": round(self.total_runtime_s, 3),
            "scenes": [s.to_dict() for s in self.scenes],
            "provisional_intent": self.provisional_intent.to_dict(),
        }


def _extract_cues(text_line: str) -> tuple[list[str], list[str]]:
    props = re.findall(r"\b(?:holds?|grabs?|picks? up|opens?|carries|places?)\s+(?:a|an|the)\s+([a-z][a-z0-9_ -]{1,32})", text_line, re.I)
    wardrobe = re.findall(r"\b(?:wearing|wears|dressed in|puts? on)\s+(?:a|an|the)?\s*([a-z][a-z0-9_ -]{1,32})", text_line, re.I)
    return [p.strip().lower() for p in props], [w.strip().lower() for w in wardrobe]


def _estimate_duration(dialogue_lines: list[dict[str, str]], action_blocks: list[str], words_per_min: float) -> float:
    words = sum(len(d["text"].split()) for d in dialogue_lines)
    dlg_s = (words / max(1.0, words_per_min)) * 60.0
    act_s = sum(max(1.5, len(b.split()) * 0.25) for b in action_blocks)
    return max(2.0, dlg_s + act_s)


def parse_screenplay(
    source_text: str,
    *,
    format: str = "auto",
    words_per_min: float = 150.0,
    intent_id: str = "screenplay_intent",
    fps: str = "24/1",
    medium: str = "realistic_3d",
) -> ScreenplayBreakdown:
    """Parse Fountain, plain-text sluglines, or structured JSON into ``ScreenplayBreakdown``."""
    if format not in ("auto", "fountain", "text", "json"):
        raise ValueError(f"Unsupported screenplay format: {format!r}")
    if not isinstance(words_per_min, (int, float)) or words_per_min <= 0:
        raise ValueError("words_per_min must be positive")
    stripped = source_text.strip()
    fmt = format
    if fmt == "auto":
        fmt = "json" if stripped.startswith("{") or stripped.startswith("[") else "fountain"

    scenes: list[ScreenplayScene] = []
    if fmt == "json":
        raw = json.loads(stripped)
        raw_scenes = raw.get("scenes", []) if isinstance(raw, dict) else raw
        for idx, s in enumerate(raw_scenes, 1):
            dlg = [{"speaker": str(d["speaker"]), "text": str(d["text"])} for d in s.get("dialogue_lines", [])]
            acts = [str(a) for a in s.get("action_blocks", [])]
            dur = float(s.get("estimated_duration_s") or _estimate_duration(dlg, acts, words_per_min))
            scenes.append(
                ScreenplayScene(
                    scene_id=str(s.get("scene_id") or f"sc_{idx:03d}"),
                    heading_prefix=str(s.get("heading_prefix") or "INT."),
                    location=str(s.get("location") or "UNKNOWN"),
                    time_of_day=str(s.get("time_of_day") or "DAY"),
                    cast=tuple(str(c) for c in s.get("cast", [])),
                    action_blocks=tuple(acts),
                    dialogue_lines=tuple(dlg),
                    prop_cues=tuple(str(p) for p in s.get("prop_cues", [])),
                    wardrobe_cues=tuple(str(w) for w in s.get("wardrobe_cues", [])),
                    estimated_duration_s=dur,
                )
            )
    else:
        lines = stripped.splitlines()
        cur_heading: tuple[str, str, str, str | None] | None = None
        cur_cast: set[str] = set()
        cur_actions: list[str] = []
        cur_dlg: list[dict[str, str]] = []
        cur_props: set[str] = set()
        cur_wardrobe: set[str] = set()
        pending_speaker: str | None = None

        def _flush() -> None:
            if cur_heading is None and not cur_actions and not cur_dlg:
                return
            prefix, loc, tod, explicit_id = cur_heading or ("INT.", "UNTITLED", "DAY", None)
            dur = _estimate_duration(cur_dlg, cur_actions, words_per_min)
            scenes.append(
                ScreenplayScene(
                    scene_id=f"sc_{explicit_id}" if explicit_id else f"sc_{len(scenes) + 1:03d}",
                    heading_prefix=prefix,
                    location=loc,
                    time_of_day=tod,
                    cast=tuple(sorted(cur_cast)),
                    action_blocks=tuple(cur_actions),
                    dialogue_lines=tuple(cur_dlg),
                    prop_cues=tuple(sorted(cur_props)),
                    wardrobe_cues=tuple(sorted(cur_wardrobe)),
                    estimated_duration_s=dur,
                )
            )

        for raw_line in lines:
            line = _NOTE_RE.sub("", raw_line).strip()
            if not line:
                pending_speaker = None
                continue
            if _TRANSITION_RE.match(line):
                pending_speaker = None
                continue
            m = _SLUG_RE.match(line)
            if m:
                _flush()
                prefix = re.sub(r"\s+", "", m.group(1).upper())
                loc = m.group(2).strip()
                tod = (m.group(3) or "DAY").strip().upper()
                explicit_id = m.group(4).strip() if m.group(4) else None
                cur_heading = (prefix, loc, tod, explicit_id)
                cur_cast, cur_actions, cur_dlg, cur_props, cur_wardrobe = set(), [], [], set(), set()
                pending_speaker = None
                continue
            if pending_speaker is not None:
                if line.startswith("(") and line.endswith(")"):
                    continue
                cur_dlg.append({"speaker": pending_speaker, "text": line})
                continue
            if _CHAR_RE.match(line) and line == line.upper() and any(c.isalpha() for c in line) and len(line) <= 42:
                speaker = re.sub(r"\s*\([^)]*\)$", "", line).strip()
                cur_cast.add(speaker)
                pending_speaker = speaker
                continue
            cur_actions.append(line)
            p_cues, w_cues = _extract_cues(line)
            cur_props.update(p_cues)
            cur_wardrobe.update(w_cues)
        _flush()

    total_s = sum(s.estimated_duration_s for s in scenes) if scenes else 2.0
    premise = "; ".join(f"{s.heading_prefix} {s.location}" for s in scenes[:3]) or "Provisional screenplay intent"
    intent = ProductionIntent(
        intent_id=intent_id,
        mode="script",
        premise=premise,
        target_runtime_s=total_s,
        timebase={"fps": fps},
        project_style={"medium": medium},
        constraints={"source_format": fmt, "scene_count": len(scenes)},
    )
    return ScreenplayBreakdown(
        scenes=tuple(scenes),
        total_runtime_s=total_s,
        provisional_intent=intent,
        format_detected=fmt,
    )
