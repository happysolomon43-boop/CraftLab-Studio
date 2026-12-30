"""Blind micro-duels: hard unit locks, the duel sheet, catch units and the sequential test.

Pure functions over plain data, so a decision can always be recomputed from the ledger instead
of trusted. A unit is one frozen setup rendered twice (champion, challenger). The picker sees a
sheet of neutral ``a``/``b`` items; which side is which, and which items are damaged catches,
lives only in the trial record.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Mapping, Sequence

from production_engine.memory import governance as G
from studio_core.io import GateFailureError, SchemaError

VISUAL_STILL = ("lighting", "look_comp", "linework")
# department -> (media kind, render tier, min seconds, max seconds)
UNIT_FORM = {
    **{d: ("still", "final", 0.0, 0.0) for d in VISUAL_STILL},
    "vfx": ("clip", "final", 1.5, 2.5),
    "camera": ("clip", "previs", 2.0, 4.0),
    "motion": ("clip", "previs", 2.0, 4.0),
    "audio": ("audio", "final", 8.0, 12.0),
}
CHOICES = ("a", "b", "none")


class TrialError(GateFailureError):
    default_code = "ERR_TRIAL"


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("\0".join(parts).encode()).digest(), "big")


def check_units(units: Sequence[Mapping[str, Any]], department: str) -> None:
    kind, tier, low, high = UNIT_FORM[department]
    if not G.UNITS_MIN <= len(units) <= G.UNITS_MAX:
        raise SchemaError(f"a duel needs {G.UNITS_MIN}..{G.UNITS_MAX} units, got {len(units)}")
    for key in ("id", "setup_sha256"):
        if len({u[key] for u in units}) != len(units):
            raise SchemaError(f"duel units must be distinct: repeated {key}")
    for u in units:
        if u["kind"] != kind or u["tier"] != tier or not low <= float(u.get("seconds", 0.0)) <= high:
            raise SchemaError(f"unit {u['id']}: {department} duels use a {tier} {kind} of {low}..{high} s")
        if u["champion"]["sha256"] == u["challenger"]["sha256"]:
            raise TrialError(f"unit {u['id']}: both sides are the same render; the change has no effect",
                             code="ERR_NO_EFFECT")


def unit_lock_failures(unit: Mapping[str, Any], department: str) -> list[str]:
    """The eight hard locks. A missing measurement fails: unmeasured is not safe."""
    champ, chal = unit["champion"]["measure"], unit["challenger"]["measure"]
    audio = department == "audio"
    required = ("lufs", "true_peak_dbtp") if audio else ("clipped_frac", "t_frame_s")
    failed = [f"{name}:unmeasured" for name in required
              if not _finite(chal.get(name)) or not _finite(champ.get(name))]
    failed += [f"{name}:unmeasured" for name in ("face_visibility", "overlay_contrast", "contact_gap_mm", "vram_gb")
               if champ.get(name) is not None and not _finite(chal.get(name))]
    ok = lambda name: _finite(chal.get(name))
    if not isinstance(champ.get("intents"), list) or not isinstance(chal.get("intents"), list):
        failed.append("intents:unmeasured")
    elif set(champ["intents"]) - set(chal["intents"]):
        failed.append("intents:lost")
    if ok("clipped_frac") and chal["clipped_frac"] > G.MAX_CLIPPED_FRAC:
        failed.append("clipped_frac")
    if ok("face_visibility") and _finite(champ.get("face_visibility")) \
            and chal["face_visibility"] < champ["face_visibility"] - G.FACE_VISIBILITY_SLACK - 1e-9:
        failed.append("face_visibility")
    if ok("overlay_contrast") and chal["overlay_contrast"] < G.MIN_OVERLAY_CONTRAST:
        failed.append("overlay_contrast")
    if ok("contact_gap_mm") and chal["contact_gap_mm"] > G.MAX_CONTACT_GAP_MM:
        failed.append("contact_gap_mm")
    if audio:
        if ok("lufs") and abs(chal["lufs"] - G.LUFS_TARGET) > G.LUFS_TOLERANCE:
            failed.append("lufs")
        if ok("lufs") and _finite(champ.get("lufs")) and abs(chal["lufs"] - champ["lufs"]) > G.AUDIO_MATCH_LU:
            failed.append("loudness_match")
        if ok("true_peak_dbtp") and chal["true_peak_dbtp"] > G.MAX_TRUE_PEAK_DBTP:
            failed.append("true_peak_dbtp")
    elif ok("t_frame_s") and _finite(champ.get("t_frame_s")) \
            and chal["t_frame_s"] > G.MAX_RENDER_RATIO * champ["t_frame_s"] + 1e-9:
        failed.append("t_frame_s")
    if ok("vram_gb") and chal["vram_gb"] > G.MAX_VRAM_GB:
        failed.append("vram_gb")
    return failed


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def build_sheet(seed: str, units: Sequence[Mapping[str, Any]],
                catches: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """The full ordered answer key. ``public_sheet`` is the part the picker may see."""
    reals = sorted(units, key=lambda u: _digest(seed, "order", u["id"]))
    per_block = G.CATCH_BLOCK - 1
    needed = math.ceil(len(reals) / per_block)
    if len(catches) < needed:
        raise SchemaError(f"{len(reals)} units need {needed} catch items, got {len(catches)}")
    key: list[dict[str, Any]] = []
    for block in range(needed):
        items = [{"unit": u["id"], "catch": False, "good": u["challenger"]["sha256"],
                  "other": u["champion"]["sha256"]} for u in reals[block * per_block:(block + 1) * per_block]]
        catch = catches[block]
        if catch["clean_sha256"] == catch["damaged_sha256"]:
            raise SchemaError("a catch item's damaged side must differ from its clean side")
        items.insert(_digest(seed, "catch", str(block)) % (len(items) + 1),
                     {"unit": f"catch{block}", "catch": True, "good": catch["clean_sha256"],
                      "other": catch["damaged_sha256"]})
        key += items
    for number, item in enumerate(key, 1):
        item["item"] = f"q{number:03d}"
        item["good_side"] = "ab"[_digest(seed, "side", item["unit"]) & 1]
    return key


def public_sheet(key: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    out = []
    for item in key:
        sides = {item["good_side"]: item["good"], "ab".replace(item["good_side"], ""): item["other"]}
        out.append({"item": item["item"], "a_sha256": sides["a"], "b_sha256": sides["b"]})
    return out


def sequential(wins: Sequence[bool]) -> dict[str, Any]:
    """The anytime-valid test over outcomes in frozen order."""
    e = 1.0
    for n, win in enumerate(wins[: G.UNITS_MAX], 1):
        e *= G.E_WIN if win else G.E_LOSS
        if e >= G.E_TARGET:
            return {"decision": "promote", "e": e, "n": n}
    return {"decision": "open", "e": e, "n": min(len(wins), G.UNITS_MAX)}


def evaluate(key: Sequence[Mapping[str, Any]], picks: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """Decide from raw picks. Order of the picks never matters; the sheet's order does."""
    position = {item["item"]: n for n, item in enumerate(key)}
    sessions: dict[str, dict[str, set[str]]] = {}
    for pick in picks:
        if pick["item"] not in position or pick["choice"] not in CHOICES:
            raise SchemaError(f"pick does not belong to this sheet: {pick['item']!r} {pick['choice']!r}")
        sessions.setdefault(pick["session"], {}).setdefault(pick["item"], set()).add(pick["choice"])
    votes: dict[str, set[str]] = {}
    void = []
    for name, answers in sorted(sessions.items()):
        last = max(position[item] for item in answers)
        missed = [i["item"] for i in key[: last + 1] if i["catch"] and answers.get(i["item"]) != {i["good_side"]}]
        if missed:
            void.append({"session": name, "missed_catches": missed})
            continue
        for item, choices in answers.items():
            votes.setdefault(item, set()).update(choices)
    wins: list[bool] = []
    for item in (i for i in key if not i["catch"]):
        if item["item"] not in votes:
            break                                   # frozen order: nothing after a gap counts yet
        wins.append(votes[item["item"]] == {item["good_side"]})   # ties and changed minds are not wins
    result = sequential(wins)
    reals = sum(not i["catch"] for i in key)
    if result["decision"] == "open" and len(wins) >= min(reals, G.UNITS_MAX):
        result["decision"] = "reject"
    return {**result, "units": reals, "wins": sum(wins[: result["n"]]), "void_sessions": void}


def solve_exposure(champion_luma: float, challenger_luma: float, *, changes_exposure: bool = False) -> float:
    """Median linear luminance match, so a brighter render cannot win by being brighter."""
    if not (champion_luma > 0 and challenger_luma > 0):
        raise TrialError("median luminance must be positive to compare brightness", code="ERR_BRIGHTNESS")
    if changes_exposure or abs(challenger_luma / champion_luma - 1.0) <= G.LUMA_SHIFT_LIMIT:
        return 0.0
    ev = math.log2(champion_luma / challenger_luma)
    if abs(ev) > 0.5:
        raise TrialError(f"brightness differs by {ev:+.2f} EV, beyond what one compensation can correct",
                         code="ERR_BRIGHTNESS")
    return round(ev, 4)
