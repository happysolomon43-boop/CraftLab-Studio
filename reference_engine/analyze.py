"""Legacy wrapper delegating full-resolution intake analysis to reference_engine.intake."""

from __future__ import annotations

from pathlib import Path

from .intake import analyze as _intake_analyze


def analyze(source, name, full=False, vlm=False, cuts=None, *, fps=None):
    """Analyze a reference video at native resolution via reference_engine.intake."""
    d = _intake_analyze(source, name, full=full, vlm=vlm, cuts=cuts, fps=fps)
    print(f"Analysis ready: {d}. Review intake/contact_sheets and populate reference_plan.json.")
    return Path(d)
