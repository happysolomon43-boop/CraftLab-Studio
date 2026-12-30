"""Apply the ``studio_releases`` a Studio Lock pins to one bundle build.

The lock maps a department to the digest of a ``studio-release/v1`` blob in studio memory.
A release is used only if the owner signed it as champion for exactly this medium, show,
department and engine. A parameter with no render hook stops the run: a proven change is
never dropped in silence. With no releases pinned, nothing here reads or writes anything.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from director_engine.creative.breakdown import SUPPORTED_MEDIUMS
from production_engine.memory import champions as C
from production_engine.memory.ledger import Ledger
from studio_core.io import GateFailureError, parse_json_strict
from studio_registry import params as P

#: Finish parameters with a render or mix hook. Everything else fails closed.
SUPPORTED = ("audio.music_duck_db", "audio.duck_release_ms", "motion.breath_amp", "compensation.exposure_ev")
EXPOSURE = "compensation.exposure_ev"


class ReleaseError(GateFailureError):
    default_code = "ERR_RELEASE"


def _engine(name: Any) -> str:
    text = str(name or "").upper()
    return "EEVEE" if "EEVEE" in text else text


def show_scope(view: Any) -> tuple[str, str]:
    """``(medium, show)`` as the sealed show view states them."""
    view = view if isinstance(view, dict) else {}
    profile = str(view.get("style_profile_id") or "")
    medium = view.get("medium") or (profile[len("style_"):] if profile.startswith("style_") else None)
    show = view.get("show")
    if medium not in SUPPORTED_MEDIUMS or not isinstance(show, str) or not show:
        raise ReleaseError("studio releases are pinned, but show_view does not name a show and a known medium",
                           code="ERR_SCOPE_CONTAMINATION")
    return medium, show


@dataclass
class Releases:
    rows: list[dict[str, Any]] = field(default_factory=list)   # department, ref, release_id, scope, params

    def _params(self, engine: Any = None):
        for row in self.rows:
            if engine is None or _engine(row["scope"]["engine"]) == _engine(engine):
                for name, value in row["params"].items():
                    yield row, name, value

    def _product(self, wanted: str, engine: Any = None) -> float:
        out = 1.0
        for _, name, value in self._params(engine):
            if name == wanted:
                out *= value
        return out

    def check_engines(self, shots: list[dict[str, Any]]) -> None:
        """A release proven on an engine this episode never renders with is a mistake in the lock."""
        used = {_engine(shot.get("engine")) for shot in shots}
        for row in self.rows:
            if _engine(row["scope"]["engine"]) not in used:
                raise ReleaseError(f"release {row['release_id']} was proven on {row['scope']['engine']}; "
                                   f"this build renders with {sorted(used)}", code="ERR_SCOPE_CONTAMINATION")

    def apply_mix(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Scale the bundle's ducking (music only; takes are untouched), inside the mixer's own limits."""
        duck = spec.get("ducking")
        if duck is None:
            return spec
        depth, release = self._product("audio.music_duck_db"), self._product("audio.duck_release_ms")
        if depth == 1.0 and release == 1.0:
            return spec
        changed = {**duck, "duck_db": max(-48.0, min(0.0, duck["duck_db"] * depth))}
        if release != 1.0:
            changed["release_ms"] = max(0.0, min(5000.0, duck.get("release_ms", 250.0) * release))
        return {**spec, "ducking": changed}

    def apply_acting(self, shots: list[dict[str, Any]]) -> list[dict[str, str]]:
        """Returns the gaps: a breath change that reached no shot with an acting pass."""
        wanted = reached = False
        for shot in shots:
            amp = self._product("motion.breath_amp", shot.get("engine"))
            wanted |= any(name == "motion.breath_amp" for _, name, _ in self._params())
            acting = shot.get("acting")
            if amp != 1.0 and acting and (shot.get("masters") or shot.get("world") or acting.get("carry")):
                acting["breath_amp"], reached = amp, True
        return [] if reached or not wanted else [
            {"id": "release:motion.breath_amp", "reason": "no shot on the proven engine has an acting pass"}]

    def apply_records(self, records: list[dict[str, Any]]) -> None:
        """Brightness compensation travels with its release into the colour settings of its shots."""
        for record in records:
            ev = sum(value for _, name, value in self._params(record.get("engine")) if name == EXPOSURE)
            if ev:
                color = dict(record.get("color") or {})
                color["exposure"] = round(float(color.get("exposure", 0.0)) + ev, 4)
                record["color"] = color

    def ledger_rows(self) -> list[dict[str, Any]]:
        return [{"param": name, "value": value, "winning_source": "studio_release", "release_id": row["release_id"]}
                for row, name, value in self._params()]


def load(lock: Mapping[str, str], view: Any, memory_root: Path | str,
         *, lock_path: Path | str | None = None) -> Releases:
    """Fetch by digest and verify every pinned release before anything is built."""
    out = Releases()
    if not lock:
        return out
    medium, show = show_scope(view)
    office = C.Office(Ledger(memory_root), lock_path=lock_path)
    for department, ref in sorted(lock.items()):
        sha = ref.split(":", 1)[-1]
        doc = parse_json_strict(office.ledger.blob(sha), label=f"release {sha[:12]}")   # digest-checked
        release = P.validate_release(doc)
        scope = release["scope"]
        if scope["department"] != department:
            raise ReleaseError(f"the lock files a {scope['department']} release under {department!r}",
                               code="ERR_SCOPE_CONTAMINATION")
        params = P.release_params(release, medium=medium, show=show, engine=scope["engine"])
        if not office.was_champion(scope, sha):
            raise ReleaseError(f"release {release.get('release_id')} was never signed as champion by the owner",
                               code="ERR_UNSIGNED_RELEASE")
        missing = sorted(n for n, v in params.items()
                         if n not in SUPPORTED and v != P.parameter(n).default)
        if missing:
            raise ReleaseError(f"this Studio cannot apply {', '.join(missing)} yet", code="ERR_CAPABILITY",
                               details={"params": missing})
        out.rows.append({"department": department, "ref": ref, "release_id": release.get("release_id"),
                         "scope": scope, "params": params})
    return out
