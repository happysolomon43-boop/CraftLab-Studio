"""Channel A in the bundle runner: measure cited clips at kit proof, honour confirmed pins in episodes.

A ``kit_proof`` run measures every ``refs_a`` clip and *proposes* style pins. Nothing is applied
until the owner writes them into ``show_view.channel_a_pins``; an episode then takes them as the
``style`` source wherever the bundle is silent.
"""
from __future__ import annotations

from pathlib import Path
from statistics import median
from typing import Any, Mapping

from reference_engine import ref_a
from studio_core.io import GateFailureError, SchemaError, safe_file
from studio_registry import params

PINS_KEY = "channel_a_pins"
# Confirmed pins the bundle renderer acts on. Anything else confirmed is declared as a capability gap.
APPLIED = ("style.cadence",)


def measure(bundle_dir: Path, bundle: Mapping[str, Any], *, ffmpeg: str = "ffmpeg",
            ffprobe: str = "ffprobe") -> list[dict[str, Any]]:
    """One profile per ``refs_a`` row. A cited clip that the bundle does not carry fails closed."""
    by_digest = {e["sha256"]: rel for rel, e in sorted(bundle["files"].items())}
    out, seen = [], set()
    for row in bundle["manifest"]["refs_a"]:
        if row["id"] in seen:
            raise SchemaError(f"reference {row['id']!r} is cited twice")
        seen.add(row["id"])
        if row["sha256"] not in by_digest:
            raise GateFailureError(f"reference {row['id']!r}: the cited clip is not in the bundle",
                                   code="ERR_REF_DRIFT")
        out.append(ref_a.profile_clip(safe_file(bundle_dir, by_digest[row["sha256"]]), ref_id=row["id"],
                                      expected_sha256=row["sha256"], ffmpeg=ffmpeg, ffprobe=ffprobe))
    return out


def propose(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """Pins the measurements support. ``terminator_softness`` is measured in pixels, not on the 0..1
    style scale, so it stays in the profiles and is never proposed."""
    if not profiles:
        return {}
    cadences = {p["cadence"] for p in profiles}
    only = next(iter(cadences)) if len(cadences) == 1 else "mixed"
    pins: dict[str, Any] = {"style.cadence": only if only in (1, 2, 3) else "mixed"}
    bands = [p["shade_bands"] for p in profiles if p["shade_bands"] >= 2]
    if bands:
        pins["style.shade_bands"] = min(8, int(round(median(bands))))
    for name, field, high in (("style.line_px_at_1080", "line_px_at_1080", 8.0), ("style.bloom", "bloom", 1.0)):
        pins[name] = round(min(high, max(0.0, median(p[field] for p in profiles))), 4)
    return pins


def confirmed(view: Any) -> dict[str, Any]:
    """The owner-confirmed pins of a ``show_view``, validated against the closed style registry."""
    pins = view.get(PINS_KEY) if isinstance(view, Mapping) else None
    if pins is None:
        return {}
    if not isinstance(pins, Mapping):
        raise SchemaError(f"show_view.{PINS_KEY} is an object of style parameters")
    pins = dict(pins)
    params.Resolver({PINS_KEY: pins})          # unknown names, wrong authority and bad values fail here
    return pins


def exposure_step(pins: Mapping[str, Any]) -> int:
    cadence = pins.get("style.cadence")
    return cadence if type(cadence) is int else 1


def gaps(pins: Mapping[str, Any]) -> list[dict[str, str]]:
    return [{"id": f"channel_a:{name}", "reason": "confirmed pin that the bundle renderer does not apply"}
            for name in sorted(pins) if name not in APPLIED]


def ledger_rows(pins: Mapping[str, Any], shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which source won the cadence of each shot, for ``execution_ledger.json``."""
    rows = []
    for shot in shots:
        source = shot.get("cadence_source", "default")
        rows.append({"param": "style.cadence", "shot": shot["id"], "value": shot["acting"]["step"],
                     "winning_source": source})
    return rows
