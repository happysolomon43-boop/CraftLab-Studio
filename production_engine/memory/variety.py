"""The frozen ``v0`` variety reel guard: a release may not make everything look alike.

A reel is ``{setup_id: {"mood": str, "features": [float, ...]}}``. All vectors are standardised
against the scope's ``v0`` reel for ever, so many small accepted steps cannot walk the baseline.
"""
from __future__ import annotations

import itertools
import math
from typing import Any, Mapping

from production_engine.memory import governance as G
from studio_core.io import SchemaError

Reel = Mapping[str, Mapping[str, Any]]
_EPS = 1e-6


def _vectors(reel: Reel, like: Reel) -> dict[str, list[float]]:
    if set(reel) != set(like) or any(reel[k]["mood"] != like[k]["mood"] for k in like):
        raise SchemaError("every reel must render the same mood-tagged setups as v0")
    width = len(next(iter(like.values()))["features"])
    out = {}
    for name, row in reel.items():
        values = [float(v) for v in row["features"]]
        if len(values) != width or not all(map(math.isfinite, values)):
            raise SchemaError(f"reel setup {name}: needs {width} finite features")
        out[name] = values
    return out


def _standardise(vectors: dict[str, list[float]], mu: list[float], sigma: list[float]) -> dict[str, list[float]]:
    return {k: [(v - m) / s for v, m, s in zip(row, mu, sigma)] for k, row in vectors.items()}


def _centroid(rows: list[list[float]]) -> list[float]:
    return [sum(column) / len(rows) for column in zip(*rows)]


def _diversity(vectors: dict[str, list[float]]) -> float:
    pairs = list(itertools.combinations(sorted(vectors), 2))
    return sum(math.dist(vectors[a], vectors[b]) for a, b in pairs) / len(pairs)


def check(v0: Reel, challenger: Reel, *, others: Mapping[str, tuple[Reel, Reel]] | None = None) -> dict[str, Any]:
    """``others`` maps another scope's name to its ``(v0 reel, champion reel)``."""
    if len(v0) < G.REEL_MIN_SETUPS:
        raise SchemaError(f"the variety reel needs at least {G.REEL_MIN_SETUPS} setups, got {len(v0)}")
    moods = sorted({row["mood"] for row in v0.values()})
    if len(moods) < 2:
        raise SchemaError("the variety reel needs at least two moods")
    base = _vectors(v0, v0)
    mu = _centroid(list(base.values()))
    sigma = [max(math.sqrt(sum((r[i] - mu[i]) ** 2 for r in base.values()) / len(base)), _EPS)
             for i in range(len(mu))]
    z0 = _standardise(base, mu, sigma)
    zc = _standardise(_vectors(challenger, v0), mu, sigma)

    failures: list[dict[str, Any]] = []
    d0, dc = _diversity(z0), _diversity(zc)
    if d0 <= _EPS:
        raise SchemaError("the v0 reel has no variety to protect; choose more different setups")
    if dc < G.DIVERSITY_FLOOR * d0:
        failures.append({"part": "diversity", "ratio": round(dc / d0, 4), "floor": G.DIVERSITY_FLOOR})

    def mood_centroid(z, mood):
        return _centroid([z[k] for k in sorted(z) if v0[k]["mood"] == mood])

    for a, b in itertools.combinations(moods, 2):
        before = math.dist(mood_centroid(z0, a), mood_centroid(z0, b))
        after = math.dist(mood_centroid(zc, a), mood_centroid(zc, b))
        if after < G.MOOD_SEPARATION_FLOOR * before - _EPS:
            failures.append({"part": "mood_separation", "moods": [a, b], "ratio": round(after / before, 4),
                             "floor": G.MOOD_SEPARATION_FLOOR})

    centre0, centre = _centroid(list(z0.values())), _centroid(list(zc.values()))
    for name, (other_v0, other_champion) in sorted((others or {}).items()):
        o0 = _centroid(list(_standardise(_vectors(other_v0, other_v0), mu, sigma).values()))
        oc = _centroid(list(_standardise(_vectors(other_champion, other_v0), mu, sigma).values()))
        before, after = math.dist(centre0, o0), math.dist(centre, oc)
        if after < G.SHOW_SEPARATION_FLOOR * before - _EPS:
            failures.append({"part": "show_separation", "other": name, "ratio": round(after / before, 4),
                             "floor": G.SHOW_SEPARATION_FLOOR})
    return {"ok": not failures, "setups": len(v0), "moods": moods, "failures": failures,
            "compared_scopes": sorted(others or {})}
