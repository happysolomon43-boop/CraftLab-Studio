"""Action ports: how long an interaction physically needs, and where its phases fall.

``T_min = base + reach + walk``. ``base`` is the sum of the five minimum phase
durations and ``reach = max(250, ceil(2000 * sqrt(d_max / a_max)))`` ms is a
symmetric accelerate/decelerate move. A shorter window is refused before any
animation is made; a longer one stretches ``anticipate``, ``operate`` and
``settle`` 20/50/30.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

from studio_core import wire
from studio_core.io import GateFailureError, SchemaError

PHASES = ("anticipate", "contact", "operate", "release", "settle")
STRETCH = {"anticipate": 0.2, "operate": 0.5, "settle": 0.3}
SAMPLE_RATE = wire.SAMPLE_RATE
MAX_CONTACT_GAP_M = 0.002


def _port(verb: str, object_class: str, sockets: tuple[str, ...], phases: tuple[int, int, int, int, int],
          d_max: float, a_max: float, walk: float, rig: str = "humanoid") -> dict[str, Any]:
    return {"rig": rig, "verb": verb, "object_class": object_class, "sockets": list(sockets),
            "phases_ms": dict(zip(PHASES, phases)), "d_max_m": d_max, "a_max_m_s2": a_max, "walk_ms_per_m": walk}


# Authored minimums for the studio's humanoid rig; not motion-capture measurements.
DEFAULT_PORTS: dict[str, Any] = {"schema": wire.ACTION_PORT_SCHEMA, "entries": [
    _port("open", "door", ("hand_r", "handle"), (150, 80, 420, 120, 180), 0.60, 6.0, 850),
    _port("close", "door", ("hand_r", "handle"), (120, 80, 380, 100, 160), 0.60, 6.0, 850),
    _port("pick_up", "handheld", ("hand_r", "grip"), (180, 120, 300, 60, 220), 0.75, 5.0, 850),
    _port("put_down", "handheld", ("hand_r", "grip"), (140, 100, 260, 100, 180), 0.70, 5.0, 850),
    _port("hand_over", "handheld", ("hand_r", "grip", "receiver"), (160, 150, 350, 120, 200), 0.70, 4.0, 850),
    _port("press", "button", ("index_r", "face"), (100, 60, 90, 60, 120), 0.45, 8.0, 850),
    _port("sit", "chair", ("pelvis", "seat"), (300, 150, 700, 100, 400), 0.45, 2.5, 900),
]}


class ActionInfeasibleError(GateFailureError):
    default_code = "ERR_ACTION_INFEASIBLE"


def validate_ports(doc: Any) -> dict[str, Any]:
    wire.validate(wire.ACTION_PORT_SCHEMA, doc)
    seen: set[tuple[str, str, str]] = set()
    for row in doc["entries"]:
        key = (row["rig"], row["verb"], row["object_class"])
        if key in seen or not all(key):
            raise SchemaError(f"Duplicate or empty action port {key}")
        seen.add(key)
        if not row["sockets"] or any(v < 0 for v in row["phases_ms"].values()) or row["phases_ms"]["contact"] <= 0 \
                or row["d_max_m"] <= 0 or row["a_max_m_s2"] <= 0 or row["walk_ms_per_m"] < 0:
            raise SchemaError(f"Action port {key}: phases, reach limits and sockets must be physical")
    return doc


def find_port(doc: dict[str, Any], rig: str, verb: str, object_class: str | None = None) -> dict[str, Any]:
    rows = [r for r in doc["entries"] if r["rig"] == rig and r["verb"] == verb
            and (object_class is None or r["object_class"] == object_class)]
    if not rows:
        raise SchemaError(f"No action port for {rig}.{verb} on {object_class or 'any object'}")
    return max(rows, key=base_ms)          # unspecified object: the slowest, so feasibility is never optimistic


def base_ms(port: dict[str, Any]) -> int:
    return sum(port["phases_ms"].values())


def reach_ms(port: dict[str, Any]) -> int:
    return max(250, math.ceil(2000.0 * math.sqrt(port["d_max_m"] / port["a_max_m_s2"])))


def walk_ms(port: dict[str, Any], walk_m: float) -> int:
    if not math.isfinite(walk_m) or walk_m < 0:
        raise SchemaError("walk distance must be a non-negative number of metres")
    return math.ceil(port["walk_ms_per_m"] * walk_m)


def t_min_ms(port: dict[str, Any], walk_m: float = 0.0) -> int:
    return base_ms(port) + reach_ms(port) + walk_ms(port, walk_m)


def t_min_table(doc: dict[str, Any]) -> dict[str, dict[str, dict[str, float]]]:
    """``rig -> verb[/object] -> {base_ms, reach_ms, walk_ms_per_m}`` for ``studio-capability/v1``."""
    validate_ports(doc)
    out: dict[str, dict[str, dict[str, float]]] = {}
    for row in doc["entries"]:
        entry = {"base_ms": base_ms(row), "reach_ms": reach_ms(row), "walk_ms_per_m": row["walk_ms_per_m"]}
        verbs = out.setdefault(row["rig"], {})
        verbs[f"{row['verb']}/{row['object_class']}"] = entry
        worst = verbs.get(row["verb"])
        if worst is None or entry["base_ms"] + entry["reach_ms"] > worst["base_ms"] + worst["reach_ms"]:
            verbs[row["verb"]] = entry
    return out


def frame_at(sample: int, fps: tuple[int, int]) -> int:
    return (int(sample) * int(fps[0])) // (SAMPLE_RATE * int(fps[1]))


def plan_contact(port: dict[str, Any], start_sample: int, end_sample: int, *, fps: tuple[int, int],
                 walk_m: float = 0.0, cue_sample: int | None = None) -> dict[str, Any]:
    """Phase boundaries (in samples) for one interaction inside ``[start_sample, end_sample)``.

    With ``cue_sample`` the contact begins exactly on the cue, so a hand meets the
    door on the click. Raises ``ERR_ACTION_INFEASIBLE`` when the window is too short.
    """
    per_ms = SAMPLE_RATE / 1000.0
    minimum = {"walk": walk_ms(port, walk_m), "anticipate": port["phases_ms"]["anticipate"], "reach": reach_ms(port),
               **{k: port["phases_ms"][k] for k in ("contact", "operate", "release", "settle")}}
    order = ("walk", "anticipate", "reach", "contact", "operate", "release", "settle")
    need = {k: math.ceil(v * per_ms) for k, v in minimum.items()}
    lengths = dict(need)
    if cue_sample is None:
        spare = (end_sample - start_sample) - sum(need.values())
        short = {"window_samples": end_sample - start_sample, "needed_samples": sum(need.values())}
        if spare < 0:
            raise ActionInfeasibleError(
                f"{port['verb']}: needs {t_min_ms(port, walk_m)} ms, the window allows "
                f"{(end_sample - start_sample) / per_ms:.0f} ms", details=short)
        anticipate, settle = int(spare * STRETCH["anticipate"]), int(spare * STRETCH["settle"])
        lengths["anticipate"] += anticipate
        lengths["settle"] += settle
        lengths["operate"] += spare - anticipate - settle
        cursor = start_sample
    else:
        before = need["walk"] + need["anticipate"] + need["reach"]
        after = need["contact"] + need["operate"] + need["release"] + need["settle"]
        if cue_sample - start_sample < before or end_sample - cue_sample < after:
            raise ActionInfeasibleError(
                f"{port['verb']}: contact on the cue needs {before / per_ms:.0f} ms before and "
                f"{after / per_ms:.0f} ms after; the window allows {(cue_sample - start_sample) / per_ms:.0f} and "
                f"{(end_sample - cue_sample) / per_ms:.0f}", details={"cue_sample": cue_sample})
        lengths["anticipate"] += cue_sample - start_sample - before
        spare = end_sample - cue_sample - after
        operate = int(spare * STRETCH["operate"] / (STRETCH["operate"] + STRETCH["settle"]))
        lengths["operate"] += operate
        lengths["settle"] += spare - operate
        cursor = start_sample
    spans = {}
    for name in order:
        spans[name] = [cursor, cursor + lengths[name]]
        cursor += lengths[name]
    contact = spans["contact"][0]
    return {"rig": port["rig"], "verb": port["verb"], "object_class": port["object_class"],
            "sockets": list(port["sockets"]), "t_min_ms": t_min_ms(port, walk_m), "phases": spans,
            "contact_sample": contact, "contact_frame": frame_at(contact, fps), "max_gap_m": MAX_CONTACT_GAP_M}


def dry_run(doc: dict[str, Any], requests: Iterable[dict[str, Any]], *, fps: tuple[int, int]) -> list[dict[str, Any]]:
    """Plan every interaction before building anything; report all the infeasible ones at once."""
    validate_ports(doc)
    plans, failures = [], []
    for request in requests:
        port = find_port(doc, request["rig"], request["verb"], request.get("object_class"))
        try:
            plans.append({"id": request["id"], **plan_contact(
                port, request["start_sample"], request["end_sample"], fps=fps,
                walk_m=request.get("walk_m", 0.0), cue_sample=request.get("cue_sample"))})
        except ActionInfeasibleError as exc:
            failures.append({"id": request["id"], "reason": str(exc)})
    if failures:
        raise ActionInfeasibleError(f"{len(failures)} infeasible action(s): {failures[0]['reason']}",
                                    details={"failures": failures})
    return plans
