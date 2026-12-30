"""Studio's bundle contracts: intent executors, their independent verifiers, and the build plan.

Contract documents (manifest ``role == "contract"``) are read through the tracing views of
``studio_registry.executors`` so every field must be consumed here or the run stops.  Executors only
*plan* (they turn a contract row into a mix-spec row, a shot or a still).  The verifiers run after the
build and measure the files on disk; they share no state with the executors.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from director_engine.creative import channel_b
from motion_engine import acting_pass, choreography
from studio_pipeline import channel_a
from studio_core.io import GateFailureError, SchemaError, safe_file
from studio_core.types import ident
from studio_registry import action_ports as A
from studio_registry import executors as E

SR = 48_000
AUDIO_DOC = "studio_contracts/audio_cues.json"
SHOTS_DOC = "studio_contracts/shots.json"
STILL_DOC = "studio_contracts/still.json"
INFORMATIONAL = ("*#/**/comment",)
ENGINES = ("EEVEE", "CYCLES")
STILL_ZONES = ("top", "center", "bottom")


def _fail(message: str, code: str = "ERR_SCHEMA") -> None:
    raise SchemaError(message, code=code)


def _deep(value: Any) -> Any:
    """Read a traced subtree completely into plain JSON."""
    if isinstance(value, Mapping):
        return {k: _deep(value[k]) for k in value}
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [_deep(v) for v in value]
    return value


def _closed(value: Any, required: tuple[str, ...], optional: tuple[str, ...], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{label}: expected an object")
    missing = [k for k in required if k not in value]
    extra = sorted(set(value) - set(required) - set(optional))
    if missing or extra:
        _fail(f"{label}: missing {missing}, unexpected {extra}")
    return value


def _integer(value: Any, label: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        _fail(f"{label}: expected an integer in [{low}, {high}], got {value!r}")
    return value


def _row(contracts: E.Contracts, target: str, document: str, section: str,
         required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    """The contract row an intent points at. Only declared keys are read; anything else stays unread."""
    name, _, pointer = target.partition("#")
    parts = pointer.split("/")[1:]
    expected_depth = 1 if section == "still" else 2
    if name != document or len(parts) != expected_depth or parts[0] != section:
        _fail(f"intent target {target!r} must be a row of {document}#/{section}", "ERR_CONTRACT_TARGET")
    node = contracts.read(target)
    if not isinstance(node, Mapping):
        _fail(f"{target}: not an object", "ERR_CONTRACT_TARGET")
    missing = [k for k in required if k not in node]
    if missing:
        _fail(f"{target}: missing {missing}")
    return {k: _deep(node[k]) for k in (*required, *optional) if k in node}


class BuildPlan:
    """What the intents ask for. ``bundle`` is the verified description from ``validate_wire_bundle``."""

    def __init__(self, bundle: dict[str, Any]):
        self.bundle = bundle
        self.root = Path(bundle["bundle_dir"])
        self.frames: int = bundle["frames"]
        self.samples: int = bundle["samples"]
        self.fps: tuple[int, int] = (bundle["fps"][0], bundle["fps"][1])
        self.files: dict[str, dict[str, Any]] = bundle["files"]
        self.takes: list[dict[str, Any]] = []
        self.cues: list[dict[str, Any]] = []
        self.dropouts: list[dict[str, Any]] = []
        self.bleeps: list[dict[str, Any]] = []
        self.shots: list[dict[str, Any]] = []
        self.still: dict[str, Any] | None = None
        self.ducking: dict[str, Any] | None = None
        self.room: dict[str, Any] | None = None
        self.anchor_pack: dict[str, Any] | None = None
        self.actions: list[dict[str, Any]] = []
        self.default_step = 1                 # exposure cadence where the bundle is silent
        self.step_source = "default"
        self._claimed: set[str] = set()
        # set after the build, for the verifiers
        self.audio_dir: Path | None = None
        self.verify_shot = None
        self.verify_still = None
        self.verify_action = None

    def asset(self, rel: Any, roles: tuple[str, ...], label: str) -> dict[str, Any]:
        """A digest-pinned bundle file of an allowed role."""
        entry = self.files.get(rel) if isinstance(rel, str) else None
        if entry is None or entry["role"] not in roles:
            _fail(f"{label}: {rel!r} is not a bundle file with role {'/'.join(roles)}", "ERR_CONTRACT_TARGET")
        safe_file(self.root, rel)
        return {"path": rel, "sha256": entry["sha256"]}

    def claim(self, target: str) -> None:
        if target in self._claimed:
            _fail(f"two intents point at {target}", "ERR_CONTRACT_TARGET")
        self._claimed.add(target)

    # ---- finalise ------------------------------------------------------------------------------
    def finalize(self, contracts: E.Contracts) -> None:
        """Read the global mix settings, then refuse any hole or orphan in the plan."""
        if AUDIO_DOC in contracts.names:
            doc = contracts.document(AUDIO_DOC)
            if "ducking" in doc and doc["ducking"] is not None:
                self.ducking = _closed(_deep(doc["ducking"]), ("duck_db",), ("attack_ms", "release_ms"), "ducking")
            if "room" in doc and doc["room"] is not None:
                room = _closed(_deep(doc["room"]), ("asset",), ("wet_db",), "room")
                ir = self.asset(room["asset"], ("baked_asset",), "room")
                self.room = {"ir_path": ir["path"], "sha256": ir["sha256"],
                             **({"wet_db": room["wet_db"]} if "wet_db" in room else {})}
        placed = sorted(t["path"] for t in self.takes)
        approved = sorted(rel for rel, e in self.files.items() if e["role"] == "take_stem")
        if placed != approved:
            raise GateFailureError(
                f"approved takes are not placed exactly once (unplaced: {sorted(set(approved) - set(placed))})",
                code="ERR_INTENT_VANISHED", details={"approved": approved, "placed": placed})
        self.shots.sort(key=lambda s: s["start_frame"])
        cursor = 0
        for shot in self.shots:
            if shot["start_frame"] != cursor:
                raise GateFailureError(f"shots must tile [0, {self.frames}) exactly: gap or overlap at frame {cursor}",
                                       code="ERR_SHOT_COVERAGE")
            cursor = shot["end_frame"]
        if cursor != self.frames:
            raise GateFailureError(f"shots cover [0, {cursor}) but the episode has {self.frames} frames",
                                   code="ERR_SHOT_COVERAGE")
        if SHOTS_DOC in contracts.names:
            doc = contracts.document(SHOTS_DOC)
            if "anchor_pack" in doc and doc["anchor_pack"] is not None:
                self.anchor_pack = channel_b.load_pack(_deep(doc["anchor_pack"]))
        self._assign_acting()

    def _assign_acting(self) -> None:
        """Give every shot its holds, its matched Channel B rows and its hand actions."""
        num, den = self.fps
        for shot in self.shots:
            beats = [{"id": b["id"], "function": b["function"], "actor": b["actor"], "authored": b["authored"],
                      "start_s": b["start_frame"] * den / num, "end_s": b["end_frame"] * den / num}
                     for b in shot.pop("beats")]
            direction = channel_b.plan(self.anchor_pack, beats) if beats and self.anchor_pack else []
            shot["acting"] = {"step": shot.pop("exposure_step"), "holds": shot.pop("holds"),
                              "direction": direction, "actions": []}
        seen: set[str] = set()
        busy: dict[str, int] = {}
        for action in sorted(self.actions, key=lambda a: (a["start_frame"], str(a["id"]))):
            shot = next((s for s in self.shots if s["start_frame"] <= action["start_frame"]
                         and action["end_frame"] <= s["end_frame"]), None)
            if shot is None:
                raise GateFailureError(f"action {action['id']} must lie inside one shot", code="ERR_SHOT_COVERAGE")
            if str(action["id"]) in seen:
                _fail(f"duplicate action id {action['id']!r}")
            seen.add(str(action["id"]))
            if action["actor"] not in {m["subject_id"] for m in shot["masters"]}:
                _fail(f"action {action['id']}: {action['actor']!r} has no master in {shot['id']}",
                      "ERR_CONTRACT_TARGET")
            if action["start_frame"] < busy.get(action["actor"], 0):
                raise GateFailureError(f"action {action['id']}: {action['actor']} still has the right hand busy",
                                       code="ERR_ACTION_INFEASIBLE")
            busy[action["actor"]] = action["end_frame"]
            shot["acting"]["actions"].append(action)
        carried: dict[str, dict[str, Any]] = {}
        for shot in self.shots:                  # an opened door stays open in the next shot
            shot["acting"]["carry"] = [carried[k] for k in sorted(carried)]
            pairs = [(a["plan"], a) for a in shot["acting"]["actions"]]
            if pairs:
                delta = choreography.state_delta(pairs, shot_id=shot["id"], end_frame=shot["end_frame"],
                                                 fps=self.fps)
                carried = choreography.carry_forward(carried, delta, pairs)

    def cuts(self) -> list[int]:
        return [s["start_frame"] for s in self.shots[1:]]

    def mix_spec(self) -> dict[str, Any]:
        spec: dict[str, Any] = {
            "schema": "studio-linked-mix/v1", "fps": list(self.fps), "frames": self.frames,
            "takes": sorted(self.takes, key=lambda r: (r["start_sample"], r["id"])),
            "cues": sorted(self.cues, key=lambda r: (r["start_sample"], r["id"])),
            "dropouts": sorted(self.dropouts, key=lambda r: r["start_sample"]),
            "bleeps": sorted(self.bleeps, key=lambda r: r["start_sample"]),
        }
        if self.ducking is not None:
            spec["ducking"] = self.ducking
        if self.room is not None:
            spec["room"] = self.room
        return spec


# ---- executors (plan only) -----------------------------------------------------------------------
def _dialogue_take(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], AUDIO_DOC, "takes", ("id", "path"))
    plan.claim(intent["target"])
    take = plan.asset(row["path"], ("take_stem",), "take")
    if intent["sample"] + plan.bundle["takes"][row["path"]]["frames"] > plan.samples:
        raise GateFailureError(f"take {row['id']} runs past the end of the episode", code="ERR_TAKE_OVERRUN")
    spec = {"id": str(row["id"]), **take, "start_sample": intent["sample"]}
    plan.takes.append(spec)
    return {"id": spec["id"], "path": spec["path"], "start_sample": spec["start_sample"]}


def _sound_cue(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], AUDIO_DOC, "cues", ("id", "bus", "asset"),
               ("gain_db", "pan", "fade_in_ms", "fade_out_ms"))
    plan.claim(intent["target"])
    dsp = [k for k in ("gain_db", "pan", "fade_in_ms", "fade_out_ms") if k in row]
    if intent["fate"] == "baked" and dsp:
        _fail(f"cue {row['id']}: a baked asset is placed untouched; remove {dsp}", "ERR_BAKED_DSP")
    asset = plan.asset(row["asset"], ("baked_asset",), "cue")
    if intent["asset_path"] is not None and intent["asset_path"] != row["asset"]:
        _fail(f"cue {row['id']}: intent asset_path differs from the contract asset", "ERR_CONTRACT_TARGET")
    spec = {"id": str(row["id"]), "bus": row["bus"], **asset, "start_sample": intent["sample"],
            **{k: row[k] for k in dsp}}
    plan.cues.append(spec)
    return {"id": spec["id"], "bus": spec["bus"], "path": spec["path"], "start_sample": spec["start_sample"],
            "gain_db": float(row.get("gain_db", 0.0))}


def _window(intent, row, plan: BuildPlan, label: str) -> tuple[int, int]:
    start = _integer(row["at_sample"], f"{label}.at_sample", 0, plan.samples - 1)
    end = _integer(row["end_sample"], f"{label}.end_sample", start + 1, plan.samples)
    if start != intent["sample"]:
        _fail(f"{label}: at_sample {start} differs from the intent sample {intent['sample']}", "ERR_CLOCK")
    return start, end


def _music_drop(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], AUDIO_DOC, "dropout_events", ("at_sample", "end_sample"), ("fade_ms",))
    plan.claim(intent["target"])
    start, end = _window(intent, row, plan, "music_drop")
    spec = {"start_sample": start, "end_sample": end, "fade_ms": row.get("fade_ms", 5)}
    plan.dropouts.append(spec)
    return spec


def _bleep(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], AUDIO_DOC, "bleeps", ("at_sample", "end_sample"), ("level_dbfs",))
    plan.claim(intent["target"])
    start, end = _window(intent, row, plan, "bleep")
    spec = {"start_sample": start, "end_sample": end,
            **({"level_dbfs": row["level_dbfs"]} if "level_dbfs" in row else {})}
    plan.bleeps.append(spec)
    return spec


def _spans(rows: Any, required: tuple[str, ...], optional: tuple[str, ...], label: str,
           start: int, end: int) -> list[dict[str, Any]]:
    """Closed rows carrying a ``[start_frame, end_frame)`` window inside the shot."""
    if not isinstance(rows, list):
        _fail(f"{label}: expected a list")
    out = []
    for i, value in enumerate(rows):
        row = _closed(value, (*required, "start_frame", "end_frame"), optional, f"{label}[{i}]")
        _integer(row["start_frame"], f"{label}[{i}].start_frame", start, end - 1)
        _integer(row["end_frame"], f"{label}[{i}].end_frame", row["start_frame"] + 1, end)
        out.append(dict(row))
    return out


def _camera(value: Any, plan: BuildPlan, label: str) -> dict[str, Any]:
    cam = _closed(value, ("id",), ("active", "location", "rotation_euler", "quat_wxyz", "lens", "dof", "track"), label)
    if not str(cam["id"]).startswith("CAM_PROD_"):
        _fail(f"{label}: production cameras are named CAM_PROD_*", "ERR_DIAG_CAMERA")
    if cam.get("dof") is not None:
        _closed(cam["dof"], (), ("enabled", "focus_distance", "aperture_fstop"), f"{label}.dof")
    if cam.get("track") is not None:
        cam["track"] = plan.asset(cam["track"], ("baked_asset",), f"{label}.track")
    return cam


def _shot(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], SHOTS_DOC, "shots",
               ("id", "start_frame", "end_frame", "engine", "samples", "cameras"),
               ("masters", "world", "true_freeze", "heaviest_frame", "holds", "beats", "exposure_step"))
    plan.claim(intent["target"])
    sid = ident(row["id"], label="shot id")
    if any(s["id"] == sid for s in plan.shots):
        _fail(f"duplicate shot id {sid!r}")
    start = _integer(row["start_frame"], f"{sid}.start_frame", 0, plan.frames - 1)
    end = _integer(row["end_frame"], f"{sid}.end_frame", start + 1, plan.frames)
    if intent["frame"] != start:
        _fail(f"{sid}: intent frame {intent['frame']} differs from start_frame {start}", "ERR_CLOCK")
    if row["engine"] not in ENGINES:
        _fail(f"{sid}: engine is one of {ENGINES}")
    cameras = [_camera(c, plan, f"{sid}.cameras[{i}]") for i, c in enumerate(row["cameras"] or [])]
    if not cameras or sum(bool(c.get("active", i == 0)) for i, c in enumerate(cameras)) != 1:
        _fail(f"{sid}: needs cameras with exactly one active")
    masters = []
    for i, entry in enumerate(row.get("masters") or []):
        master = _closed(entry, ("subject_id", "path"), (), f"{sid}.masters[{i}]")
        masters.append({"subject_id": ident(master["subject_id"], label="subject_id"),
                        **plan.asset(master["path"], ("baked_asset",), "master")})
    world = None
    if row.get("world") is not None:
        block = _closed(row["world"], ("path", "collection"), (), f"{sid}.world")
        world = {"collection": str(block["collection"]), **plan.asset(block["path"], ("baked_asset",), "world")}
    freeze = row.get("true_freeze", False)
    if not isinstance(freeze, bool):
        _fail(f"{sid}: true_freeze is a boolean")
    heavy = _integer(row.get("heaviest_frame", (start + end - 1) // 2), f"{sid}.heaviest_frame", start, end - 1)
    shot = {"id": sid, "start_frame": start, "end_frame": end, "engine": row["engine"],
            "samples": _integer(row["samples"], f"{sid}.samples", 1, 4096), "cameras": cameras,
            "masters": masters, "world": world, "true_freeze": freeze, "heaviest_frame": heavy,
            "exposure_step": _integer(row.get("exposure_step", plan.default_step), f"{sid}.exposure_step", 1, 3),
            "cadence_source": "bundle" if "exposure_step" in row else plan.step_source,
            "holds": _spans(row.get("holds") or [], ("subject_id",), ("true_freeze",), f"{sid}.holds", start, end),
            "beats": _spans(row.get("beats") or [], ("id", "function", "actor"), ("authored",), f"{sid}.beats",
                            start, end)}
    cast = {m["subject_id"] for m in masters}
    for hold in shot["holds"]:
        hold["true_freeze"] = bool(hold.get("true_freeze", freeze))
        hold["seed"] = acting_pass.actor_seed(plan.bundle["bundle_ref"], hold["subject_id"])
    for beat in shot["beats"]:
        beat.setdefault("authored", [])
    strangers = sorted(({h["subject_id"] for h in shot["holds"]} | {b["actor"] for b in shot["beats"]}) - cast)
    if strangers:
        _fail(f"{sid}: holds or beats name actors with no master in this shot: {strangers}", "ERR_CONTRACT_TARGET")
    plan.shots.append(shot)
    return {"id": sid, "start_frame": start, "end_frame": end}


def _still(intent, contracts, plan: BuildPlan):
    row = _row(contracts, intent["target"], STILL_DOC, "still", ("source_frame", "overlay_text"), ("zone", "scale"))
    plan.claim(intent["target"])
    zone, scale = row.get("zone", "bottom"), row.get("scale", 1.0)
    if zone not in STILL_ZONES:
        _fail(f"still zone is one of {STILL_ZONES}")
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.25 <= scale <= 1.0:
        _fail("still scale (crop fraction) is in [0.25, 1]")
    text = row["overlay_text"]
    if not isinstance(text, str) or len(text) > 120 or any(ord(c) < 32 for c in text):
        _fail("still overlay_text is a single line of at most 120 characters")
    plan.still = {"source_frame": _integer(row["source_frame"], "still.source_frame", 0, plan.frames - 1),
                  "overlay_text": text, "zone": zone, "scale": float(scale)}
    return dict(plan.still)


def _action(intent, contracts, plan: BuildPlan):
    """A physical interaction. Planning it here is the CPU dry run: too short a window stops the build."""
    optional = ("cue_sample", "walk_m", "receiver", "end_pos_m", "end_quat_wxyz", "angle_rad")
    row = _row(contracts, intent["target"], SHOTS_DOC, "actions",
               ("id", "subject_id", "verb", "object_class", "object_id", "socket", "start_frame", "end_frame"),
               optional)
    plan.claim(intent["target"])
    start = _integer(row["start_frame"], "action.start_frame", 0, plan.frames - 1)
    end = _integer(row["end_frame"], "action.end_frame", start + 1, plan.frames)
    num, den = plan.fps
    first, last = (start * SR * den + num - 1) // num, min((end * SR * den) // num, plan.samples)
    cue = row.get("cue_sample")
    if cue is not None and cue != intent["sample"]:
        _fail(f"action {row['id']}: cue_sample differs from the intent sample {intent['sample']}", "ERR_CLOCK")
    port = A.find_port(A.DEFAULT_PORTS, "humanoid", row["verb"], row["object_class"])
    choreography.check_request(port, {**row, "actor": row["subject_id"]})
    contact = A.plan_contact(port, first, last, fps=plan.fps, walk_m=row.get("walk_m", 0.0), cue_sample=cue)
    plan.actions.append({**row, "actor": row["subject_id"], "plan": contact})
    return {"id": str(row["id"]), "contact_frame": contact["contact_frame"]}


# ---- verifiers (measure the built files) -----------------------------------------------------------
def _tolerance(intent: dict[str, Any]) -> int:
    return max(0, int(round(float(intent["check"]["tol_ms"]) * SR / 1000.0)))


def _unscaled(plan: BuildPlan, bus: str):
    """A stem with the shared master gain divided out, read back from disk."""
    import numpy as np
    import soundfile as sf

    stem, rate = sf.read(str(plan.audio_dir / "stems" / f"{bus}.wav"), dtype="float64", always_2d=True)
    gain = np.fromfile(plan.audio_dir / "studio" / "master_gain.f32", dtype="<f4").astype(np.float64)
    if rate != SR or len(stem) != plan.samples or len(gain) != plan.samples:
        raise GateFailureError(f"{bus} stem does not match the episode clock", code="ERR_CLOCK")
    out = np.zeros(len(stem))
    live = gain > 1e-6
    out[live] = stem[live].mean(axis=1) / gain[live]
    return out


def _placement(plan: BuildPlan, bus: str, asset: str, start: int, tol: int, min_coef: float,
               masks: list[dict[str, Any]]):
    """Matched filter: where does ``asset`` actually sit on ``bus``, and how strongly."""
    import numpy as np
    import soundfile as sf

    data, _ = sf.read(str(safe_file(plan.root, asset)), dtype="float64", always_2d=True)
    template = data.mean(axis=1)[: min(10 * SR, plan.samples - start)]
    signal = _unscaled(plan, bus)
    for window in masks:                                     # regions another intent deliberately rewrites
        a, b = window["start_sample"], window["end_sample"]
        signal[a:b] = 0.0
        lo, hi = max(a - start, 0), max(b - start, 0)
        template[lo:hi] = 0.0
    energy = float(np.dot(template, template))
    if energy <= 0.0:
        return True, {"note": "asset is silent or fully inside a muted window"}
    reach = max(4800, tol + 480)
    first = start - reach
    segment = np.zeros(len(template) + 2 * reach)
    lo, hi = max(first, 0), min(first + len(segment), len(signal))
    segment[lo - first:hi - first] = signal[lo:hi]
    size = 1 << int(math.ceil(math.log2(len(segment) + len(template))))
    cross = np.fft.irfft(np.fft.rfft(segment, size) * np.conj(np.fft.rfft(template, size)), size)[: 2 * reach + 1]
    best = int(np.argmax(cross))
    if cross[reach] >= 0.999 * cross[best]:                  # periodic material: prefer the requested place
        best = reach
    lag, coef = best - reach, float(cross[best] / energy)
    return abs(lag) <= tol and coef >= min_coef, {"lag_samples": lag, "coefficient": round(coef, 4)}


def _verify_take(intent, result, plan: BuildPlan):
    return _placement(plan, "dialogue", result["path"], result["start_sample"], _tolerance(intent), 0.9, plan.bleeps)


def _verify_cue(intent, result, plan: BuildPlan):
    bus = result["bus"]
    masks = plan.dropouts if bus == "music" else []
    floor = 0.25 * 10 ** (result["gain_db"] / 20.0)
    if bus == "music" and plan.ducking is not None:
        floor *= 10 ** (float(plan.ducking["duck_db"]) / 20.0)
    return _placement(plan, bus, result["path"], result["start_sample"], _tolerance(intent), floor, masks)


def _verify_drop(intent, result, plan: BuildPlan):
    import numpy as np

    fade = int(round(float(result["fade_ms"]) * SR / 1000.0))
    a, b = result["start_sample"] + fade, max(result["end_sample"] - fade, result["start_sample"] + fade)
    peak = float(np.max(np.abs(_unscaled(plan, "music")[a:b]))) if b > a else 0.0
    return peak <= 1e-6, {"peak_inside": peak, "window": [a, b]}


def _verify_bleep(intent, result, plan: BuildPlan):
    import numpy as np

    a, b = result["start_sample"], result["end_sample"]
    window = _unscaled(plan, "dialogue")[a:b]
    if len(window) < 480:
        return float(np.max(np.abs(window))) > 0.0, {"note": "window too short for a spectrum"}
    spectrum = np.abs(np.fft.rfft(window * np.hanning(len(window))))
    hz = float(np.argmax(spectrum) * SR / len(window))
    return abs(hz - 1000.0) <= max(5.0, SR / len(window)), {"dominant_hz": round(hz, 2)}


def _verify_shot(intent, result, plan: BuildPlan):
    return plan.verify_shot(result["id"])


def _verify_still(intent, result, plan: BuildPlan):
    return plan.verify_still(result)


def _verify_action(intent, result, plan: BuildPlan):
    return plan.verify_action(result["id"])


KINDS = {
    "dialogue_take": (_dialogue_take, _verify_take),
    "sound_cue": (_sound_cue, _verify_cue),
    "music_drop": (_music_drop, _verify_drop),
    "bleep": (_bleep, _verify_bleep),
    "shot": (_shot, _verify_shot),
    "still_spec": (_still, _verify_still),
    "action": (_action, _verify_action),
}


def registry() -> E.ExecutorRegistry:
    reg = E.ExecutorRegistry()
    for kind, (execute, verify) in KINDS.items():
        reg.register(kind, execute, verify)
    return reg


def plan_bundle(bundle: dict[str, Any], documents: dict[str, Any], *, pins: Mapping[str, Any] | None = None):
    """Net 1 + net 2: run every intent and refuse unread contract fields. Returns (plan, registry, ledger)."""
    contracts = E.Contracts(documents, informational=INFORMATIONAL)
    plan = BuildPlan(bundle)
    if pins and type(pins.get("style.cadence")) is int:
        plan.default_step, plan.step_source = channel_a.exposure_step(pins), channel_a.PINS_KEY
    reg = registry()
    ledger = reg.dispatch(bundle["intent_ledger"]["intents"], contracts, plan, require_full_read=False)
    plan.finalize(contracts)
    reg.require_full_read(contracts)
    return plan, reg, ledger
