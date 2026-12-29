"""The one authoritative production breakdown of a project, and the references bound to it.

A creative score names a breakdown digest, a style profile and a clock. This
module derives all three from the project on disk, so those names are checked
against real artifacts and never merely against their spelling.

Inputs, all inside the project folder: the native production clock, optional
``production_intent.json``, optional ``narrative_graph.json`` (causal graph,
validated before use), optional ``animatic_stats.json`` (measured screen weight)
and ``production.json``'s ``style_profile``. ``production_breakdown.json`` is
the persisted result and must equal what those inputs compile to today.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio_core.io import read_json_strict, write_json_atomic
from studio_core.types import need, parse_fps

from .breakdown import ProductionBreakdown, ProductionIntent, compile_breakdown
from .screen_weight import verify_animatic_stats

BREAKDOWN_NAME = "production_breakdown.json"
INTENT_NAME = "production_intent.json"
GRAPH_NAME = "narrative_graph.json"
STATS_NAME = "animatic_stats.json"
VIEWS_NAME = "screen_views.json"
SERIES_BIBLE_NAME = "series_bible.json"


def _optional(folder: Path, name: str) -> dict[str, Any] | None:
    path = folder / name
    return read_json_strict(path) if path.is_file() else None


def series_bible_sha256(folder: Path | str) -> str | None:
    """Return pinned ``SeriesBible.sha256()`` when ``series_bible.json`` exists in ``folder``."""
    doc = _optional(Path(folder), SERIES_BIBLE_NAME)
    if doc is None:
        return None
    from .series_bible import SeriesBible

    return SeriesBible.from_dict(doc).sha256()


def project_intent(folder: Path, mode: str, clock: dict[str, Any]) -> ProductionIntent:
    """The declared intent, or a deterministic one derived from the project and its clock."""
    declared = _optional(folder, INTENT_NAME)
    if declared is not None:
        return ProductionIntent.from_dict(declared)
    meta = _optional(folder, "production.json") or {}
    style = meta.get("style_profile") or {"medium": "realistic_3d"}
    rate = parse_fps(clock["fps"])
    return ProductionIntent(
        intent_id="project", mode=mode if mode in ("script", "reference", "hybrid", "series") else "script",
        premise=str(meta.get("title") or f"{mode} production"),
        target_runtime_s=clock["total_frames"] / rate.to_float(), timebase={"fps": rate.as_str()},
        project_style={"medium": style} if isinstance(style, str) else dict(style))


def compiled(folder: Path | str, mode: str, clock: dict[str, Any],
             animatic_stats: dict[str, Any] | None = None) -> ProductionBreakdown:
    """What the project's current inputs compile to."""
    folder = Path(folder)
    outline = {"shots": [{"shot_id": s["shot_id"], "start_frame": s["start_frame"], "end_frame": s["end_frame"]}
                         for s in clock["segments"]]}
    graph = _optional(folder, GRAPH_NAME)
    stats = _optional(folder, STATS_NAME) if animatic_stats is None else animatic_stats
    if stats is not None and stats.get("sw_source") != "prior":
        verify_animatic_stats(stats, folder, views=_optional(folder, VIEWS_NAME), clock=clock, require_seal=True)
    if stats and stats.get("assets_outline"):
        outline["assets"] = stats["assets_outline"]
    return compile_breakdown(project_intent(folder, mode, clock), graph, animatic_stats=stats, clock=clock,
                             outline=outline)


def current(folder: Path | str, mode: str, clock: dict[str, Any]) -> ProductionBreakdown:
    """The project's breakdown. A persisted one is re-verified and must not be stale."""
    folder = Path(folder)
    expected = compiled(folder, mode, clock)
    path = folder / BREAKDOWN_NAME
    if path.is_file():
        doc = read_json_strict(path)
        need(bool(doc.get("sha256")), f"{BREAKDOWN_NAME} is not sealed")
        stored = ProductionBreakdown.from_dict(doc)                      # recomputes the digest
        need(stored.sha256 == expected.sha256,
             f"{BREAKDOWN_NAME} is stale: the clock, style, narrative graph or screen weights changed; rebuild it")
    return expected


def write(folder: Path | str, record: ProductionBreakdown) -> Path:
    path = Path(folder) / BREAKDOWN_NAME
    write_json_atomic(path, record.to_dict(), sort_keys=True)
    return path


def references(record: ProductionBreakdown, *, folder: Path | str | None = None) -> dict[str, Any]:
    """The three fields a creative score must carry (plus optional ``series_bible_sha256``)."""
    out = {"breakdown_sha256": record.sha256, "style_profile_id": record.style_profile_id,
           "timebase_ref": {k: record.timebase_ref[k]
                            for k in ("fps_num", "fps_den", "total_frames", "time_contract_sha256")}}
    if folder is not None:
        sb_sha = series_bible_sha256(folder)
        if sb_sha is not None:
            out["series_bible_sha256"] = sb_sha
    return out
