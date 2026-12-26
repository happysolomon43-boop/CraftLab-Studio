"""Legacy wrapper delegating full-resolution frame export to reference_engine.intake."""

from __future__ import annotations

from .intake import inspect_frames as _intake_inspect_frames


def inspect_frames(source, start, end, step, out):
    """Export native-resolution PNG frames in [start, end] via reference_engine.intake."""
    written = _intake_inspect_frames(source, start, end, step, out)
    print(f"{len(written)} exact full-resolution source frames exported to {out}")
    return written
