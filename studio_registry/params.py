"""One authority class per parameter, so sources never collide, and the closed ``finish`` registry.

Every parameter belongs to exactly one class, each class names who may set it and
in which order, and every resolution is logged as ``(value, winning_source)``.
``finish`` parameters are the only ones ``Studio-RSI`` may move: bounded relative
multipliers that cannot touch meaning, thresholds, loudness or identity.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from studio_core.io import GateFailureError, SchemaError

AUTHORITY_CHAIN: dict[str, tuple[str, ...]] = {
    "binding": ("bundle",),                                                 # words, timing, cuts, cues, marks
    "identity": ("bundle", "show_view"),                                    # heights, palette, outfits, voices
    "style": ("bundle", "channel_a_pins", "style_profile"),                 # cadence, shade bands, linework
    "finish": ("bundle", "show_view", "style_profile", "studio_release"),   # rim gain, bloom, overshoot, duck
    "feel": ("bundle", "show_view", "channel_b"),                           # gaze lead, reaction delay, settle
}
SOURCES = tuple(sorted({s for chain in AUTHORITY_CHAIN.values() for s in chain}))
RELEASE_SCHEMA = "studio-release/v1"
DEPARTMENTS = ("lighting", "look_comp", "linework", "camera", "motion", "vfx", "audio")


@dataclass(frozen=True)
class Parameter:
    name: str
    authority: str
    kind: str                       # "number" | "int" | "text" | "data" | "cadence"
    low: float | None = None
    high: float | None = None
    default: Any = None
    department: str | None = None   # finish only


def _finish(name: str, low: float = 0.5, high: float = 1.5, default: float = 1.0) -> Parameter:
    return Parameter(name, "finish", "number", low, high, default, name.split(".")[0])


_FIXED = [
    *(Parameter(f"binding.{n}", "binding", "data") for n in ("words", "timing", "cuts", "cues", "marks")),
    Parameter("style.cadence", "style", "cadence"),
    Parameter("style.shade_bands", "style", "int", 2, 8),
    Parameter("style.line_px_at_1080", "style", "number", 0.0, 8.0),
    Parameter("style.terminator_softness", "style", "number", 0.0, 1.0),
    Parameter("style.bloom", "style", "number", 0.0, 1.0),
    Parameter("feel.gaze_lead_ms", "feel", "number", 0.0, 600.0, 120.0),
    Parameter("feel.reaction_delay_ms", "feel", "number", 0.0, 1500.0, 250.0),
    Parameter("feel.settle_damping", "feel", "number", 0.0, 1.0, 0.6),
    Parameter("feel.anticipation_frac", "feel", "number", 0.0, 0.5, 0.15),
    _finish("lighting.rim_gain"), _finish("lighting.fill_ratio_mult"),
    _finish("look_comp.bloom_thresh", 0.75, 1.25), _finish("look_comp.terminator_softness"),
    _finish("linework.width_mult", 0.7, 1.4), _finish("linework.crease_deg", 0.85, 1.15),
    _finish("camera.headroom_bias", 0.85, 1.15), _finish("camera.ease_curve", 0.5, 1.5),
    _finish("motion.overshoot", 0.0, 1.5), _finish("motion.settle_damping", 0.75, 1.25),
    _finish("motion.breath_amp", 0.5, 1.25),
    _finish("vfx.dust_density_mult", 0.0, 1.5), _finish("vfx.flash_gain", 0.5, 1.25),
    _finish("audio.music_duck_db", 0.75, 1.25), _finish("audio.duck_release_ms", 0.5, 2.0),
    Parameter("compensation.exposure_ev", "finish", "number", -0.5, 0.5, 0.0, "look_comp"),
]
PARAMETERS: dict[str, Parameter] = {p.name: p for p in _FIXED}
# Identity facts are per subject: ``identity.height_m.<actor>`` and so on.
_PREFIXES: dict[str, Parameter] = {
    "identity.height_m.": Parameter("identity.height_m.*", "identity", "number", 0.05, 30.0),
    "identity.palette.": Parameter("identity.palette.*", "identity", "data"),
    "identity.outfit.": Parameter("identity.outfit.*", "identity", "text"),
    "identity.voice_id.": Parameter("identity.voice_id.*", "identity", "text"),
}


class AuthorityError(GateFailureError):
    default_code = "ERR_AUTHORITY"


def parameter(name: str) -> Parameter:
    if name in PARAMETERS:
        return PARAMETERS[name]
    for prefix, spec in _PREFIXES.items():
        if name.startswith(prefix) and len(name) > len(prefix):
            return spec
    raise AuthorityError(f"Unknown parameter {name!r}; the registry is closed", code="ERR_UNKNOWN_PARAM")


def check_value(name: str, value: Any) -> Any:
    spec = parameter(name)
    if spec.kind == "data":
        if value is None:
            raise SchemaError(f"{name}: a value is required")
        return value
    if spec.kind == "text":
        if not isinstance(value, str) or not value:
            raise SchemaError(f"{name}: expected non-empty text")
        return value
    if spec.kind == "cadence":
        if value != "mixed" and (type(value) is not int or value not in (1, 2, 3)):
            raise SchemaError(f"{name}: expected 1, 2, 3 or 'mixed'")
        return value
    number_ok = type(value) is int if spec.kind == "int" else \
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if not number_ok or not spec.low <= value <= spec.high:
        raise SchemaError(f"{name}: expected a {spec.kind} in [{spec.low}, {spec.high}], got {value!r}")
    return value


class Resolver:
    """Resolve parameters from named sources. Misplaced or conflicting values fail at construction."""

    def __init__(self, sources: dict[str, dict[str, Any]]):
        for source, values in sources.items():
            if source not in SOURCES:
                raise AuthorityError(f"Unknown parameter source {source!r}")
            for name, value in values.items():
                spec = parameter(name)
                if source not in AUTHORITY_CHAIN[spec.authority]:
                    raise AuthorityError(f"{source} has no authority over {spec.authority} parameter {name}")
                check_value(name, value)
        bundle, view = sources.get("bundle", {}), sources.get("show_view", {})
        clashes = sorted(n for n in set(bundle) & set(view)
                         if parameter(n).authority == "identity" and bundle[n] != view[n])
        if clashes:
            raise AuthorityError(f"Bundle contradicts locked show identity: {', '.join(clashes)}",
                                 code="ERR_SHOW_LOCK_CONFLICT", details={"params": clashes})
        self._sources = sources
        self._log: dict[str, tuple[Any, str]] = {}

    def resolve(self, name: str) -> Any:
        spec = parameter(name)
        for source in AUTHORITY_CHAIN[spec.authority]:
            if name in self._sources.get(source, {}):
                self._log[name] = (self._sources[source][name], source)
                return self._log[name][0]
        if spec.authority == "binding":
            raise AuthorityError(f"{name} is binding and the bundle does not give it", code="ERR_BINDING_MISSING")
        self._log[name] = (spec.default, "default")
        return spec.default

    def resolve_all(self, names: Iterable[str]) -> dict[str, Any]:
        return {name: self.resolve(name) for name in names}

    def ledger(self) -> list[dict[str, Any]]:
        return [{"param": name, "value": value, "winning_source": source}
                for name, (value, source) in sorted(self._log.items())]


# ---- studio-release/v1 -------------------------------------------------------------
def validate_release(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or set(doc) - {"schema", "release_id", "scope", "params", "parent"} \
            or doc.get("schema") != RELEASE_SCHEMA:
        raise SchemaError(f"Expected a closed {RELEASE_SCHEMA} document")
    scope = doc.get("scope")
    if not isinstance(scope, dict) or set(scope) != {"medium", "show", "department", "engine"} \
            or not all(isinstance(v, str) and v for v in scope.values()) or scope["department"] not in DEPARTMENTS:
        raise SchemaError("release scope needs medium, show, department and engine")
    params = doc.get("params")
    if not isinstance(params, dict) or not params:
        raise SchemaError("a release changes at least one finish parameter")
    for name, value in params.items():
        spec = parameter(name)
        if spec.authority != "finish":
            raise AuthorityError(f"A release may only carry finish parameters, not {name}")
        if spec.department != scope["department"] and name != "compensation.exposure_ev":
            raise AuthorityError(f"{name} is outside the {scope['department']} department",
                                 code="ERR_SCOPE_CONTAMINATION")
        check_value(name, value)
    return doc


def release_params(doc: Any, *, medium: str, show: str, engine: str) -> dict[str, Any]:
    """The multipliers of a release, refused outside the exact scope they were proven in."""
    release = validate_release(doc)
    wanted = {"medium": medium, "show": show, "engine": engine}
    wrong = {k: (release["scope"][k], v) for k, v in wanted.items() if release["scope"][k] != v}
    if wrong:
        raise AuthorityError(f"Release {release.get('release_id')} was proven for a different scope: {wrong}",
                             code="ERR_SCOPE_CONTAMINATION", details={"mismatch": {k: list(v) for k, v in wrong.items()}})
    return dict(release["params"])
