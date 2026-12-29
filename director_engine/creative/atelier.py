"""Creative treatment -> native production plan. One director, one clock, one coordinator.

Schema: ``cinematic-atelier/v2`` (with explicit ``migrate_atelier_v1_to_v2`` helper).
The model supplies interpretation; deterministic code enforces the authoring contract
paired with the stage-scoped ``studio_registry.catalog`` (< 4,096 B).
"""

import base64
import copy
import hashlib
import io
import json
import re
from pathlib import Path

from fabrication_engine.content import SYMBOLIC_CARRIERS
from production_engine import inventory, workflow
from reference_engine.common import ROOT, digest, read, write
from studio_core.types import (
    array,
    clock_check,
    fields,
    ident,
    integer,
    need as _base_need,
    number,
    parse_fps,
    text,
    token,
)
from studio_registry import catalog as registry_catalog

from vfx_engine.recipe import (
    SIMULATED_BUILDERS,
    brief_from_intent,
    compile_scene_effect,
    effect_revision,
    scene_effect,
    uncached_layers,
)

from . import audio_edit, binding, media, narrative, policy, sequence
from .breakdown import SUPPORTED_MEDIUMS, resolve_style
from .knowledge import retrieve

SCHEMA = "cinematic-atelier/v2"
LEGACY_SCHEMA_V1 = "cinematic-atelier/v1"
REGISTRY_BEGIN = "<!-- REGISTRY:BEGIN -->"
REGISTRY_END = "<!-- REGISTRY:END -->"
DIRECTING_CONTRACT_PATH = ROOT / "docs" / "directing_contract.md"
MODEL_CONTRACT_PATH = Path(__file__).with_name("model_contract.md")
BATCH_WINDOW = 16
BATCH_OVERLAP = 2
DEFAULT_EVIDENCE_MAX_EDGE = 1280
MIN_EVIDENCE_MAX_EDGE = 480
MAX_EVIDENCE_MAX_EDGE = 2048

NATIVE_FIELDS = (
    "set",
    "place",
    "do",
    "props",
    "motion",
    "facial",
    "articulation",
    "articulated",
    "physics",
    "outfit_assets",
    "wardrobe",
    "life",
    "sound_cues",
)
CAM_FIELDS = (
    "on",
    "size",
    "move",
    "amount",
    "az",
    "height",
    "follow",
    "world_az",
    "fov",
    "el",
    "roll",
    "side",
    "top_y",
    "width",
    "pan",
    "tilt",
    "dolly",
    "drift",
    "orbit",
    "orbit_drift",
    "decay",
    "lead",
)
MAX_BEAT_EFFECTS = 16
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_VFX_BRIEF_REQUIRED = (
    "brief_id",
    "shot_id",
    "span_frames",
    "physical_intent",
    "target_bounds_m",
    "style_profile_id",
    "priority",
)


def need(ok, message):
    _base_need(ok, "Cinematic Atelier: " + message)


def _get_action_fields(role=None):
    return registry_catalog.action_schema(role=role)


def _ports_for(cast, catalog):
    """Each cast role's own action schema, resolved from the bound character's capability record."""
    records = {r["id"]: r for r in catalog if r.get("kind") == "character"}
    return {role: registry_catalog.action_ports(records.get(asset)) for role, asset in cast.items()}


def path(d, mode):
    return Path(d) / ("reference_plan.json" if mode == "reference" else "plan.json")


def _validate_timebase_ref(tb):
    fields(tb, ("fps_num", "fps_den", "total_frames", "time_contract_sha256"), label="timebase_ref")
    integer(tb["fps_num"], 1, 1_000_000, "timebase_ref.fps_num")
    integer(tb["fps_den"], 1, 1_000_000, "timebase_ref.fps_den")
    parse_fps(f"{tb['fps_num']}/{tb['fps_den']}")
    integer(tb["total_frames"], 1, 10_000_000, "timebase_ref.total_frames")
    need(isinstance(tb["time_contract_sha256"], str) and bool(_SHA256_RE.fullmatch(tb["time_contract_sha256"])), "time_contract_sha256 must be 64-hex SHA-256")
    return tb


def _validate_vfx_briefs(raw_briefs):
    out = []
    seen = set()
    for item in array(raw_briefs, 256, "vfx_briefs"):
        fields(item, _VFX_BRIEF_REQUIRED, ("status", "params", "notes", "recipe", "caches"), label="vfx_brief")
        bid = text(item["brief_id"], "brief_id", 128)
        need(bid not in seen, f"duplicate vfx brief_id: {bid}")
        seen.add(bid)
        need(isinstance(item["shot_id"], (str, int)), "vfx_brief.shot_id invalid")
        span = item["span_frames"]
        need(
            isinstance(span, list)
            and len(span) == 2
            and type(span[0]) is int
            and type(span[1]) is int
            and 0 <= span[0] < span[1],
            "vfx_brief.span_frames must be half-open [start, end)",
        )
        text(item["physical_intent"], "vfx_brief.physical_intent", 1000)
        bounds = item["target_bounds_m"]
        need(
            isinstance(bounds, dict)
            and "min" in bounds
            and "max" in bounds
            and isinstance(bounds["min"], list)
            and isinstance(bounds["max"], list)
            and len(bounds["min"]) == 3
            and len(bounds["max"]) == 3,
            "vfx_brief.target_bounds_m requires min/max 3-vectors",
        )
        vector(bounds["min"], 3, 10000, "vfx_brief.target_bounds_m.min")
        vector(bounds["max"], 3, 10000, "vfx_brief.target_bounds_m.max")
        text(item["style_profile_id"], "vfx_brief.style_profile_id", 128)
        need(type(item["priority"]) is int and 0 <= item["priority"] <= 10, "vfx_brief.priority must be 0..10")
        rec = copy.deepcopy(item)
        need("recipe" in item or "caches" not in item, f"vfx brief {bid}: caches belong to a recipe")
        # Status is derived, never taken from the author: a brief without a recipe draws nothing.
        rec["status"] = "awaiting_recipe"
        out.append(rec)
    return out


def migrate_atelier_v1_to_v2(doc, breakdown, timebase):
    """Explicitly migrate a legacy ``cinematic-atelier/v1`` score document to ``v2``."""
    need(isinstance(doc, dict), "score document must be an object")
    need(doc.get("schema") == LEGACY_SCHEMA_V1, f"expected {LEGACY_SCHEMA_V1} input for migration")
    migrated = copy.deepcopy(doc)
    migrated["schema"] = SCHEMA
    bd_sha = breakdown.sha256 if hasattr(breakdown, "sha256") else breakdown.get("sha256")
    style_id = breakdown.style_profile_id if hasattr(breakdown, "style_profile_id") else breakdown.get("style_profile_id")
    need(isinstance(bd_sha, str) and bool(_SHA256_RE.fullmatch(bd_sha)), "migration requires valid breakdown_sha256")
    need(isinstance(style_id, str) and bool(style_id.strip()), "migration requires valid style_profile_id")
    migrated["breakdown_sha256"] = bd_sha
    migrated["style_profile_id"] = style_id
    migrated["timebase_ref"] = copy.deepcopy(_validate_timebase_ref(timebase))
    vfx_briefs = []
    for idx, eff in enumerate(doc.get("timed_effects", []) or []):
        need(isinstance(eff, dict), "timed_effects entries must be objects")
        # Legacy effects carry a half-open start_frame/end_frame window; never invent one.
        span = eff.get("span_frames", [eff.get("start_frame"), eff.get("end_frame")])
        need(isinstance(span, list) and len(span) == 2 and all(type(v) is int for v in span),
             f"timed effect {idx} has no frame window to migrate")
        row = {
            "brief_id": f"migrated_vfx_{idx:03d}",
            "shot_id": eff.get("shot_id", 0),
            "span_frames": list(span),
            "physical_intent": str(eff.get("intent") or eff.get("description") or "migrated timed effect"),
            "target_bounds_m": copy.deepcopy(eff.get("target_bounds_m") or {"min": [-1.0, -1.0, 0.0], "max": [1.0, 1.0, 2.0]}),
            "style_profile_id": style_id,
            "priority": int(eff.get("priority", 5)),
        }
        if eff.get("id"):
            row["notes"] = f"migrated from legacy timed effect {str(eff['id'])[:64]}; author its recipe and check its shot"
        vfx_briefs.append(row)
    migrated.pop("timed_effects", None)
    migrated["vfx_briefs"] = _validate_vfx_briefs(vfx_briefs)
    return migrated


def _shot_style(ctx, shot_id):
    """The resolved style profile a shot renders with."""
    styled = (ctx.get("shot_styles") or {}).get(str(shot_id)) or ctx.get("style_profile")
    if styled:
        return styled
    profile_id = (ctx.get("bindings") or {}).get("style_profile_id", "")
    medium = profile_id.removeprefix("style_")
    return resolve_style(medium).to_dict() if medium in SUPPORTED_MEDIUMS else {}


def compile_vfx_brief(item, ctx):
    """``(vfx entry, graph)`` for one brief with a recipe: what every beat it covers will show."""
    bid = item["brief_id"]
    clock = ctx["clock"]
    segment = next((s for s in clock["segments"] if str(s["shot_id"]) == str(item["shot_id"])), None)
    need(segment is not None, f"vfx brief {bid}: no shot is called {item['shot_id']!r}")
    start, end = item["span_frames"]
    need(segment["start_frame"] <= start < segment["end_frame"],
         f"vfx brief {bid}: span_frames are film frames and must begin inside shot {item['shot_id']!r} "
         f"[{segment['start_frame']}, {segment['end_frame']})")
    need(end <= clock["total_frames"], f"vfx brief {bid}: the effect runs past the end of the film")
    style = _shot_style(ctx, item["shot_id"])
    cadence = (style.get("animation_rules") or {}).get("exposure_cadence") or style.get("framerate_cadence") or "on-1s"
    try:
        brief = brief_from_intent(item, fps=clock["fps"], render_family=style.get("render_family"))
        entry = scene_effect({"brief": brief, "caches": item.get("caches", {}), "cadence": cadence})
        graph = compile_scene_effect(entry, clock["fps"])
    except ValueError as error:
        raise ValueError(f"Cinematic Atelier: vfx brief {bid}: {error}") from error
    return entry, graph


def bake_request(score, ctx, brief_id):
    """``(vfx entry, fps)`` for one brief of a score that cannot compile until its layers are baked."""
    need(isinstance(score, dict) and isinstance(ctx, dict) and isinstance(ctx.get("clock"), dict),
         "a bake needs the authored score and the context from `creative-context`")
    stated = score.get("source_token")
    need(stated is None or stated == ctx.get("source_token"),
         "the context was prepared for a different source than this score; prepare it again")
    rows = _validate_vfx_briefs(score.get("vfx_briefs", []))
    row = next((r for r in rows if r["brief_id"] == brief_id), None)
    need(row is not None, f"the score has no vfx brief called {brief_id!r}; it has: "
         + (", ".join(r["brief_id"] for r in rows) or "none"))
    need("recipe" in row, f"vfx brief {brief_id}: it has no recipe, so there is nothing to bake")
    entry, _ = compile_vfx_brief(row, ctx)
    return entry, ctx["clock"]["fps"]


def _place_vfx(briefs, plan, protected, ctx):
    """Put every compiled effect on each beat it covers; return the briefs with what became of them."""
    out = copy.deepcopy(briefs)
    for row in out:
        if "recipe" not in row:
            continue
        entry, graph = compile_vfx_brief(row, ctx)
        bid = row["brief_id"]
        missing = uncached_layers(graph, entry["caches"])
        need(not missing,
             f"vfx brief {bid}: {', '.join(missing)} needs a pinned cache. Bake it with "
             f"`production_studio.py physics bake --context <context.json> --score <score.json> --effect {bid}`"
             " and add the printed caches to the brief")
        stray = sorted(set(entry["caches"]) - {n["id"] for n in graph.nodes if n["type"] in SIMULATED_BUILDERS})
        need(not stray, f"vfx brief {bid}: no simulated layer is called {', '.join(stray)}")
        start, end = row["span_frames"]
        beats = []
        for i, segment in enumerate(ctx["clock"]["segments"]):
            if max(start, segment["start_frame"]) >= min(end, segment["end_frame"]):
                continue
            physics = copy.deepcopy(plan["beats"][i].get("physics", {}))
            placed = physics.setdefault("vfx", [])
            need(all(e.get("brief", {}).get("id") != bid for e in placed),
                 f"vfx brief {bid}: beat {i} already places an effect with this id")
            placed.append({**copy.deepcopy(entry), "segment_start_frame": segment["start_frame"]})
            need(len(placed) <= MAX_BEAT_EFFECTS, f"beat {i} has more than {MAX_BEAT_EFFECTS} effects")
            plan["beats"][i]["physics"] = physics
            protected[i]["physics"] = copy.deepcopy(physics)
            beats.append(i)
        row.update(status="compiled", graph_sha256=graph.sha256, beats=beats)
        if not entry["caches"]:          # a cached effect's revision also covers the cache files
            row["revision"] = effect_revision(graph, {})
    return out


def _inject_registry_contract(registry_payload):
    """Fail-closed contract builder combining directing_contract.md registry slot and immutable model_contract.md."""
    need(DIRECTING_CONTRACT_PATH.is_file(), f"missing directing contract: {DIRECTING_CONTRACT_PATH}")
    need(MODEL_CONTRACT_PATH.is_file(), f"missing immutable model contract: {MODEL_CONTRACT_PATH}")
    contract_doc = DIRECTING_CONTRACT_PATH.read_text(encoding="utf-8")
    need(REGISTRY_BEGIN in contract_doc and REGISTRY_END in contract_doc, "directing_contract.md missing REGISTRY markers")
    payload_bytes = registry_payload.encode("utf-8")
    need(0 < len(payload_bytes) <= 4096, f"registry payload size {len(payload_bytes)} exceeds 4096 bytes")
    before, rest = contract_doc.split(REGISTRY_BEGIN, 1)
    _, after = rest.split(REGISTRY_END, 1)
    slotted = f"{before}{REGISTRY_BEGIN}\n{registry_payload}\n{REGISTRY_END}{after}"
    base_contract = MODEL_CONTRACT_PATH.read_text(encoding="utf-8")
    return base_contract + "\n\n" + slotted


def partition_shot_batches(shots, window=BATCH_WINDOW, overlap=BATCH_OVERLAP):
    """Deterministically partition shot lists > 24 into overlapping windows."""
    n = len(shots)
    if n <= 24:
        return [(0, n, list(shots))]
    step = max(1, window - overlap)
    batches = []
    start = 0
    while start < n:
        end = min(n, start + window)
        batches.append((start, end, list(shots[start:end])))
        if end >= n:
            break
        start += step
    return batches


def group_beats(d, groups):
    """Join adjacent source sentences before clock/voice preparation, never retime audio."""
    d = Path(d)
    need(workflow.mode(d) in ("script", "hybrid"), "reference source cuts cannot be regrouped")
    with workflow.lock(d):
        p = d / "plan.json"
        doc = read(p)
        need(
            not any((d / x).exists() for x in ("timings.json", "audio/vo.wav", "creative_direction.json", "script_preview_manifest.json", "script_approval.json")),
            "group narration before its clock or creative direction exists",
        )
        need(
            not doc.get("cast") and all(set(b) <= {"text", "set", "place", "do"} and not b.get("place") and not b.get("do") for b in doc["beats"]),
            "only an unplaced source skeleton can be grouped",
        )
        n = len(doc["beats"])
        array(groups, 512, "beat groups")
        need(groups and all(type(x) is int and 1 <= x <= n for x in groups) and sum(groups) == n, "beat groups must cover every original sentence exactly once")
        original = " ".join((d / "script.txt").read_text(encoding="utf8").split())
        need(original == " ".join(" ".join(b["text"].split()) for b in doc["beats"]), "source narration differs")
        if (d / "original_script.txt").exists():
            need(original == " ".join((d / "original_script.txt").read_text(encoding="utf-8-sig").split()), "original script differs")
        old = doc["beats"]
        rows = []
        i = 0
        for count in groups:
            rows.append({"text": " ".join(" ".join(b["text"].split()) for b in old[i : i + count]), "set": "baseplate", "place": {}, "do": []})
            i += count
        doc["beats"] = rows
        write(p, doc)
        return {"original_beats": n, "grouped_beats": len(rows), "groups": groups, "script_sha256": digest(d / "script.txt")}


def sound_assets():
    return sorted({re.sub(r"_[0-9]+$", "", p.stem) for p in (ROOT / "assets/sfx").glob("*.wav") if not p.stem.startswith("amb_")})


def sound_design(score, mode):
    if mode == "reference":
        need("sound_design" not in score, "reference soundtrack cannot be redesigned")
        return {"music": "protected", "foley": "protected", "ambience": False, "captions": "protected"}
    defaults = {"music": "none", "foley": "physical", "ambience": False, "captions": "none"}
    v = score.get("sound_design", {})
    fields(v, (), tuple(defaults), label="sound and presentation design")
    v = {**defaults, **v}
    need(
        v["music"] in ("none", "provided", "legacy_synth")
        and v["foley"] in ("authored_only", "physical", "native")
        and type(v["ambience"]) is bool
        and v["captions"] in ("none", "native_word"),
        "invalid sound/presentation choice",
    )
    return v


def source_context(d, clock=None, brief="", catalog=None, role=None):
    d = Path(d)
    mode = workflow.mode(d)
    p = read(path(d, mode))
    from production_engine.time_contracts import clock as native_clock

    actual = native_clock(d, mode)
    if clock is None:
        clock = actual
    else:
        need(clock == actual, "supplied clock differs from authoritative native clock")
    clock_check(clock)
    need(len(p["beats"]) == len(clock["segments"]), "source beats and clock disagree")
    meta = read(d / "production.json") if (d / "production.json").is_file() else {}
    if mode == "reference":
        ref = read(d / "reference.json")
        need(digest(d / ref["reference"]) == ref["sha256"], "reference bytes changed")
        source = {"reference_sha256": ref["sha256"]}
        beats = [{"shot_id": b["shot_id"], "source_description": b.get("description", ""), "start_frame": b["start_frame"], "end_frame": b["end_frame"]} for b in p["beats"]]
        need(all(all(b[k] == seg[k] for k in ("shot_id", "start_frame", "end_frame")) for b, seg in zip(beats, clock["segments"])), "reference plan changed source segments")
        if (d / "production_evidence/evidence.json").is_file():
            source["evidence_sha256"] = digest(d / "production_evidence/evidence.json")
        protected = [{k: v for k, v in b.items() if k != "source_description"} for b in beats]
    else:
        audio_mode = p.get("audio_mode") or meta.get("audio_mode")
        has_voice = (d / "audio/vo.wav").is_file() and (d / "timings.json").is_file()
        if (audio_mode in ("silent", "music_only") or not has_voice) and not has_voice:
            source = {"audio_mode": audio_mode or "silent", "plan_sha256": digest(path(d, mode))}
            beats = [{"text": b.get("text", ""), "beat_sheet": b.get("intent", b.get("description", ""))} for b in p["beats"]]
            protected = beats
        else:
            original = d / "original_script.txt"
            source_file = original if original.is_file() else d / "script.txt"
            source = {"script_sha256": digest(source_file), "audio_sha256": digest(d / "audio/vo.wav"), "timings_sha256": digest(d / "timings.json")}
            need(meta.get("source_sha256", source["script_sha256"]) == source["script_sha256"], "original script changed")
            script = " ".join(source_file.read_text(encoding="utf-8-sig").split())
            need(script == " ".join((d / "script.txt").read_text(encoding="utf8").split()) == " ".join(" ".join(b["text"].split()) for b in p["beats"]), "source narration changed")
            beats = [{"text": b["text"]} for b in p["beats"]]
            protected = beats
        if mode == "hybrid":
            from reference_engine.common import project

            refd = project(meta["visual_project"])
            r = read(refd / "reference.json")
            need(digest(refd / r["reference"]) == r["sha256"] == meta["visual_sha256"], "hybrid reference changed")
            source["visual_sha256"] = r["sha256"]
            if (refd / "production_evidence/evidence.json").is_file():
                source["visual_evidence_sha256"] = digest(refd / "production_evidence/evidence.json")
    bound = {"mode": mode, "source": source, "clock": clock, "beats": protected}
    if mode == "reference" and (d / "editorial_policy.json").is_file():
        bound["editorial_policy"] = policy.get(d)
    registered = media.catalog(d)
    if registered:
        bound["editorial_media"] = registered
    base = token(bound)
    if catalog is None:
        catalog = inventory.catalog()
    relevant = [
        x
        for x in catalog
        if x.get("kind") in ("set", "character", "prop", "starter_rig", "premium_asset", "simulation_cache", "articulated_rig", "external_asset_source", "photograph")
        and not (x.get("kind") == "prop" and x.get("id") in SYMBOLIC_CARRIERS)
    ]
    from character_engine.faces import MOODS
    from motion_engine.clips import LIBRARY

    registry_payload = registry_catalog.for_stage("direction", role=role, max_bytes=4096)
    registry_sha = hashlib.sha256(registry_payload.encode("utf-8")).hexdigest()
    action_schemas = _get_action_fields(role=role)
    breakdown = binding.current(d, mode, clock)
    bindings = binding.references(breakdown)
    query = brief + " " + " ".join(b.get("text", b.get("source_description", "")) for b in beats)
    return {
        **bound,
        "beats": beats,
        "source_token": base,
        "bindings": bindings,
        "style_profile": copy.deepcopy(breakdown.style_profile),
        "shot_styles": copy.deepcopy(breakdown.shot_styles),
        "brief": brief,
        "catalog": relevant,
        "registry_payload": registry_payload,
        "registry_sha256": registry_sha,
        "knowledge": retrieve(query, 16),
        "portrait_library": {
            "faces": [{k: r[k] for k in ("id", "name", "mood", "intensity", "style", "mode", "capabilities")} for r in catalog if r.get("kind") == "portrait_face"],
            "instruction": "Choose source artwork by ID using Character Atelier portrait recipes; only prepared IDs may be selected with facial face_asset keys. Visible production faces require independently controllable blink, gaze and lip_sync; incompatible portraits block executable production. Bind speech to the actual speaking role. Use character_studio.py face-list and face-preview for individual review.",
        },
        "native_contract": {
            "actions": action_schemas,
            "actions_by_character": {r["id"]: registry_catalog.action_ports(r) for r in relevant if r.get("kind") == "character"},
            "action_rule": "Validate each action against actions_by_character[cast[who]]. Copy bindings.breakdown_sha256, bindings.style_profile_id and bindings.timebase_ref into the score unchanged.",
            "camera_fields": CAM_FIELDS,
            "motion_clips": list(LIBRARY),
            "moods": list(MOODS),
            "time": "actions/shots use integer frame relative to beat; native advanced tracks use seconds relative to beat except prop display_tracks, which use absolute canonical integer frames; original source clock is immutable",
            "transitions": sorted(sequence.CUTS | sequence.FADES | sequence.OVERLAPS),
            "advanced_fields": list(NATIVE_FIELDS),
            "sound_assets": sound_assets(),
            "audio_bridge_assets": sorted(audio_edit.assets()),
        },
    }


def vector(v, n, limit=720, label="vector"):
    need(isinstance(v, list) and len(v) == n, label + " length")
    return [number(x, -limit, limit, label) for x in v]


def action(a, roles, duration, fps, props, mode, ports=None):
    need(isinstance(a, dict) and isinstance(a.get("do"), str), "unsupported action")
    need(a.get("who") in roles, "action targets unplaced actor")
    action_map = (ports or {}).get(a["who"]) or _get_action_fields()
    need(a["do"] in action_map, f"unsupported action {a['do']!r} for role {a['who']!r}")
    verb = a["do"]
    fields(a, ("frame", "who", "do"), (*action_map[verb], "until_frame") if verb in ("alive", "hold", "give", "eat", "sit", "hug") else action_map[verb], label="action")
    frame = integer(a["frame"], 0, duration - 1, "action frame")
    r = {k: copy.deepcopy(v) for k, v in a.items() if k not in ("frame", "until_frame")}
    r["at"] = frame / fps
    if "until_frame" in a:
        r["until"] = integer(a["until_frame"], frame + 1, duration, "action end") / fps
    if verb in ("walk", "run"):
        vector(a.get("to"), 2, label="destination")
    if verb == "point":
        vector(a.get("xy"), 2, label="point")
    if verb in ("hug", "give", "high_five", "help_up"):
        target = a.get("target" if verb == "help_up" else "to")
        need(target in roles and target != a["who"], "invalid interaction partner")
    if verb == "turn":
        number(a.get("yaw"), -360, 360, "yaw")
    if verb == "look":
        number(a.get("turn", 0), -90, 90, "head turn")
        number(a.get("nod", 0), -60, 60, "head nod")
    if verb == "jump":
        for k in ("dx", "dy"):
            number(a.get(k, 0), -30, 30, k)
        if "height" in a:
            number(a["height"], 0.1, 30, "jump height")
    from character_engine.faces import ALIASES, MOODS

    if "face" in a:
        need(a["face"] in MOODS or a["face"] in ALIASES, "unknown face")
    if verb == "face":
        need("face" in a, "face action needs mood")
    if "side" in a:
        need(a["side"] in ("l", "r"), "wave side")
    if "on" in a:
        ident(a["on"], "seat")
    if verb == "hold":
        need(a.get("item") is not None, "Author a named held prop with motion.attachments and an explicit pose")
    if "item" in a:
        need(a["item"] not in SYMBOLIC_CARRIERS, "Author a named fabricated content carrier with motion.attachments and an explicit pose")
        from production_engine.inventory import ADAPTER_REGISTRY

        hi_fn = ADAPTER_REGISTRY.get_hook("hand_items")
        if callable(hi_fn):
            need(a["item"] in hi_fn(), "unknown hand item")
        else:
            ident(a["item"], "hand item")
    if "arm" in a:
        need(a["arm"] == "down", "unsupported hold arm option")
    if verb == "pose":
        from motion_engine.runtime import expanded
        from production_engine.inventory import ADAPTER_REGISTRY

        pose = a.get("pose")
        need(isinstance(pose, (str, dict)), "missing pose")
        if isinstance(pose, str):
            np_fn = ADAPTER_REGISTRY.get_hook("native_poses")
            if callable(np_fn):
                need(pose in np_fn(), "unknown native pose")
            else:
                ident(pose, "pose")
        else:
            expanded(pose)
        if "keep" in a:
            need(type(a["keep"]) is bool, "invalid pose keep")
        if "hold" in a:
            number(a["hold"], 0, duration / fps, "pose hold")
    return r


def props_compile(raw, available, duration, fps):
    out = []
    names = set()
    for p in array(raw, 128, "props"):
        fields(p, ("name", "pos"), ("prop", "size", "color", "yaw", "scale", "path", "show", "hide", "material_name", "components", "display_tracks"), label="prop")
        n = ident(p["name"], "prop name")
        need(n not in names, "duplicate prop name")
        names.add(n)
        vector(p["pos"], 3, label="prop position")
        if "prop" in p:
            need(p["prop"] not in SYMBOLIC_CARRIERS, "Use a published fabricated prop with the authored content")
            need(p["prop"] in available, "unknown library prop")
        else:
            need("size" in p, "box requires size")
            need(all(x > 0 for x in vector(p["size"], 3, 120, "box size")), "invalid box size")
            need(not set(p) & {"path", "show", "hide", "scale"}, "box path/visibility needs library prop")
        if "color" in p:
            need(isinstance(p["color"], str) and re.fullmatch(r"#[0-9a-fA-F]{6}", p["color"]), "invalid prop colour")
        if "material_name" in p:
            ident(p["material_name"], "material name")
        if "scale" in p:
            number(p["scale"], 0.01, 10, "prop scale")
        if "yaw" in p:
            number(p["yaw"], -360, 360, "prop yaw")
        for k in ("show", "hide"):
            if k in p:
                number(p[k], 0, duration / fps, k)
        if "show" in p and "hide" in p:
            need(p["show"] < p["hide"], "prop visibility interval")
        if "path" in p:
            prev = -1
            for q in array(p["path"], 2048, "prop path"):
                need(isinstance(q, list) and 4 <= len(q) <= 7, "invalid prop path key")
                number(q[0], 0, duration / fps, "prop key time")
                need(q[0] > prev, "prop path not ordered")
                prev = q[0]
                [number(v, -720, 720, "prop key") for v in q[1:]]
                if len(q) == 7:
                    number(q[6], 0.01, 10, "prop path scale")
        if "components" in p:
            from physics_engine.assets import joint_tracks, resolve

            need("prop" in p, "Component animation needs a registered prop")
            joint_tracks(resolve(p["prop"], n, p["pos"], p.get("yaw", 0), p.get("scale", 1)), p["components"], lambda t: t, duration / fps)
        if "display_tracks" in p:
            from fabrication_engine.displays import validate_tracks

            need("prop" in p, "Display tracks need a published prop")
            validate_tracks(p["prop"], p["display_tracks"])
        out.append(copy.deepcopy(p))
    return out, names


def camera(raw, placed, names, frame, fps):
    c = fields(raw, ("on", "size", "move"), CAM_FIELDS, label="camera")
    need(c["size"] in ("wide", "medium", "close", "xclose"), "invalid shot size")
    need(c["move"] in ("hold", "push", "pull", "orbit"), "unknown camera move")
    targets = [c["on"]] if isinstance(c["on"], str) else c["on"]
    need(isinstance(targets, list) and 0 < len(targets) <= 32 and all(isinstance(t, str) and (t in placed or t.startswith("prop:") and t[5:] in names) for t in targets), "camera has unknown subject")
    for k, (a, b) in {"amount": (0, 0.6), "az": (-180, 180), "fov": (15, 100), "el": (-80, 80), "roll": (-10, 10), "side": (-5, 5), "top_y": (0.05, 0.95), "width": (0.1, 1), "pan": (-90, 90), "tilt": (-60, 60), "dolly": (0, 1), "drift": (-1, 1), "orbit": (-120, 120), "orbit_drift": (-2, 2), "decay": (0.1, 0.99), "lead": (0, 1)}.items():
        if k in c:
            number(c[k], a, b, "camera " + k)
    for k in ("follow", "world_az"):
        if k in c:
            need(type(c[k]) is bool, "invalid camera " + k)
    need(c.get("height", "chest") in ("chest", "ground", "high", "shoulder"), "invalid camera height")
    need(c["move"] != "hold" or c.get("amount", 0) == 0, "hold camera cannot push")
    return {**copy.deepcopy(c), "at": frame / fps, "amount": c.get("amount", 0)}


def bounded_tree(value, depth=0):
    need(depth < 20, "native data nesting exceeds limit")
    if isinstance(value, dict):
        need(len(value) <= 256 and all(isinstance(k, str) and len(k) <= 128 for k in value), "invalid native data mapping")
        for k, v in value.items():
            need(k not in ("file", "filename", "path_to_file", "blend", "script", "command", "shell", "code", "url", "endpoint"), "external execution/path fields forbidden in native data")
            bounded_tree(v, depth + 1)
    elif isinstance(value, list):
        need(len(value) <= 4096, "native list too long")
        for v in value:
            bounded_tree(v, depth + 1)
    elif isinstance(value, str):
        need(len(value) <= 4000 and "\x00" not in value, "invalid native string")
    elif type(value) in (int, float):
        number(value, -1e8, 1e8, "native numeric value")
    else:
        need(value is None or type(value) is bool, "invalid JSON value")


def check_editorial_captions(transitions, sound, plan):
    if any(t["kind"] in sequence.OVERLAPS | {"retime", "replace"} for t in transitions):
        need(sound["captions"] != "native_word" and not plan.get("captions"), "advanced picture editing requires uncaptioned picture; baked captions would be retimed")


CONTENT_CAPABILITIES = {
    "authored_typography",
    "authored_surface_imagery",
    "identity_bound_imagery",
    "dynamic_display",
    "functional_visual_state",
    "architectural_graphic_mounts",
    "mapped_graphic_surface",
    "static_graphic_content",
    "native_content",
}


def check_content_declarations(requirements, bindings, plan, clock):
    """New direction binds exact content across every visible scheduled frame."""
    import math

    for r in requirements:
        if CONTENT_CAPABILITIES.intersection(r.get("capabilities", [])):
            need(bool(r.get("content")), "Authored content capability needs exact surface assertions: " + r["id"])
    covered = {}
    native_covered = {}
    authored = set()
    for r in bindings:
        for s in r["spans"]:
            for p in s.get("content", []):
                authored.add((s["beat"], p["instance"], p["asset"]))
                if "state" in p or "stream_frames" in p:
                    covered.setdefault((s["beat"], p["instance"], p["surface"]), []).append((s["start_frame"], s["end_frame"]))
                if "native_value" in p:
                    native_covered.setdefault((s["beat"], p["instance"], p["asset"], p["surface"]), []).append((s["start_frame"], s["end_frame"]))
    fps = clock["fps"]
    for i, (b, seg) in enumerate(zip(plan["beats"], clock["segments"])):
        for p in b.get("props", []):
            for surface in p.get("display_tracks", {}):
                lo = seg["start_frame"] + math.ceil(p.get("show", 0) * fps - 1e-8)
                hi = min(seg["end_frame"], seg["start_frame"] + math.ceil(p.get("hide", (seg["end_frame"] - seg["start_frame"]) / fps) * fps - 1e-8))
                for a, z in sorted(covered.get((i, p["name"], surface), [])):
                    if a <= lo < z:
                        lo = z
                need(lo >= hi, "Timed display needs required content coverage throughout each scene: " + p["name"] + "/" + surface)

    from physics_engine import assets
    from production_engine import world_library
    from visual_asset_engine.construction.publication import native_metadata

    semantic = {}
    sets = {}
    native_cache = {}

    def native_for(kind, asset):
        key = (kind, asset)
        if key not in native_cache:
            native_cache[key] = native_metadata(kind, asset)
        return native_cache[key]

    def native_coverage(i, kind, asset, instance, lo, hi):
        native = native_for(kind, asset)
        if native is None:
            return False
        for surface in native[2]["source_content"]:
            end = lo
            for a, z in sorted(native_covered.get((i, instance, asset, surface), [])):
                if a <= end < z:
                    end = z
            need(end >= hi, "Native content requires exact coverage throughout the visible interval: " + instance + "/" + surface)
        return True

    def needs_content(asset):
        if not asset:
            return False
        if asset not in semantic:
            p_ev = assets.LIB / asset / "fabrication_evidence.json"
            semantic[asset] = False
            if (assets.LIB / asset / "manifest.json").is_file():
                raw = read(assets.LIB / asset / "manifest.json")
                if raw.get("schema") == 3:
                    _, _, nr = native_for(raw["native_kind"], asset)
                    semantic[asset] = bool(nr["source_content"])
                    return semantic[asset]
            if p_ev.is_file():
                _, _ = assets.get(asset)
                e = read(p_ev)
                semantic[asset] = any(layer["kind"] in ("text", "image") for a in e["artworks"].values() for layer in a["layers"])
        return semantic[asset]

    for i, b in enumerate(plan["beats"]):
        for p in b.get("props", []):
            asset = p.get("prop")
            seg = clock["segments"][i]
            lo = max(seg["start_frame"], seg["start_frame"] + math.ceil(p.get("show", 0) * fps - 1e-8))
            hi = min(seg["end_frame"], seg["start_frame"] + math.ceil(p.get("hide", (seg["end_frame"] - seg["start_frame"]) / fps) * fps - 1e-8))
            if asset and lo < hi and native_coverage(i, "prop", asset, p["name"], lo, hi):
                continue
            if needs_content(asset):
                need((i, p["name"], asset) in authored, "Authored graphic instance needs an exact content assertion in this scene: " + p["name"])
        for role, rig in b.get("articulated", {}).items():
            if rig.get("asset"):
                seg = clock["segments"][i]
                native_coverage(i, "articulated_rig", rig["asset"], role, seg["start_frame"], seg["end_frame"])
        name = b.get("set")
        if not name:
            continue
        if name not in sets:
            world = world_library.resolve_world(name)
            library = world_library.legacy_library()
            if world is not None:
                sets[name] = {"mounts": world.manifest.get("mounts", [])}
            else:
                sets[name] = library.set_meta(name) if library is not None else {}
        meta = sets[name]
        if "native_collection" in meta:
            seg = clock["segments"][i]
            need(native_coverage(i, "set", name, name, seg["start_frame"], seg["end_frame"]), "Native set collection missing")
            continue
        for mount in meta.get("mounts", []):
            if needs_content(mount["asset_id"]):
                need((i, name + "_" + mount["id"], mount["asset_id"]) in authored,
                     "Authored architectural graphic needs an exact content assertion in this scene: " + mount["id"])
        for o in meta.get("reference_geometry", []):
            if o.get("kind") != "library" or not needs_content(o.get("prop")):
                continue
            need("architecture" in meta and "id" in o, "Content-bearing set artwork needs a named architectural mount: " + name)
            need((i, name + "_" + o["id"], o["prop"]) in authored, "Authored architectural graphic needs an exact content assertion in this scene: " + o["id"])


def check_content_edits(bindings, transitions):
    from .compositing import window

    for r in bindings:
        if not any("content" in s for s in r["spans"]):
            continue
        for t in transitions:
            a, z = window(t)
            need(max(a, r["start_frame"]) >= min(z, r["end_frame"]), "Picture edit overlaps an exact content interval; author the native state on the protected clock: " + r["id"])


def compile_score(score, ctx, original):
    bounded_tree(score)
    need(isinstance(score, dict), "creative score must be an object")
    if score.get("schema") == LEGACY_SCHEMA_V1:
        raise ValueError("Cinematic Atelier: unsupported creative score schema 'cinematic-atelier/v1'; migrate v1 explicitly")
    fields(
        score,
        (
            "schema",
            "source_token",
            "approach",
            "treatment",
            "cast",
            "dossiers",
            "canon",
            "initial_knowledge",
            "initial_states",
            "events",
            "beats",
            "requirements",
            "breakdown_sha256",
            "style_profile_id",
            "timebase_ref",
            "vfx_briefs",
        ),
        ("reference_characters", "sound_design", "retimes", "audio_bridges", "visual_edits"),
        label="creative score",
    )
    need(score["schema"] == SCHEMA, f"unsupported creative score schema {score.get('schema')!r}; migrate v1 explicitly")
    need(score["source_token"] == ctx["source_token"], "stale or mismatched source/clock")
    need(isinstance(score["breakdown_sha256"], str) and bool(_SHA256_RE.fullmatch(score["breakdown_sha256"])), "breakdown_sha256 must be 64-hex SHA-256")
    text(score["style_profile_id"], "style_profile_id", 128)
    timebase_ref = copy.deepcopy(_validate_timebase_ref(score["timebase_ref"]))
    vfx_briefs = _validate_vfx_briefs(score["vfx_briefs"])
    bound = ctx.get("bindings")
    need(isinstance(bound, dict), "the context carries no authoritative bindings; build it with source_context()")
    need(score["breakdown_sha256"] == bound["breakdown_sha256"], "breakdown_sha256 does not identify this production's breakdown")
    need(score["style_profile_id"] == bound["style_profile_id"], "style_profile_id is not this production's resolved style")
    need(timebase_ref == bound["timebase_ref"], "timebase_ref differs from the authoritative production clock")
    need(all(b["style_profile_id"] == bound["style_profile_id"] for b in vfx_briefs), "vfx brief names a different style profile")

    need(score["approach"] in ("literal", "interpretive", "visual_retelling"), "unsupported approach; script rewriting is not authorized")
    if ctx["mode"] == "reference" and not sequence.recut_allowed(ctx):
        need(score["approach"] == "literal", "reference source is protected")
    sound = sound_design(score, ctx["mode"])
    t = fields(score["treatment"], ("thesis", "audience", "visual_world", "sound", "choice_reason", "alternatives"), label="treatment")
    for k in ("thesis", "audience", "visual_world", "sound", "choice_reason"):
        text(t[k], k)
    for a in array(t["alternatives"], 8, "alternative treatments"):
        fields(a, ("idea", "tradeoff"), label="alternative")
        text(a["idea"])
        text(a["tradeoff"])
    requirement_rows = array(score["requirements"], 128, "requirements")
    for r in requirement_rows:
        need(isinstance(r, dict) and r.get("status") == "resolved", "unresolved authoring requirement: " + str(r))
    cat = {k: {r["id"] for r in ctx["catalog"] if r["kind"] == k} for k in ("set", "character", "prop")}
    cast = score["cast"]
    need(isinstance(cast, dict) and len(cast) <= 64, "invalid cast")
    for role, asset in cast.items():
        ident(role)
        ident(asset)
        need(asset in cat["character"], "unknown or uncalibrated character " + asset)
    beats = array(score["beats"], 512, "beats")
    need(len(beats) == len(original["beats"]) == len(ctx["clock"]["segments"]), "beat count changed")
    for b in beats:
        fields(b, ("intent", "performance", "native", "shots"), ("cinematic", "description"), label="creative beat")
        text(b["intent"], "beat intention")
        text(b["performance"], "performance direction")
    shots, transitions = sequence.compile_shots(score, ctx)
    ledger = narrative.analyze(score, ctx, shots)
    bridges = audio_edit.compile_bridges(score, ctx)
    check_editorial_captions(transitions, sound, original)
    plan = copy.deepcopy(original)
    plan["cast"] = copy.deepcopy(cast)
    mode = ctx["mode"]
    fps = ctx["clock"]["fps"]
    ports = _ports_for(cast, ctx["catalog"])
    overrides = {}
    if mode == "reference":
        chars = score.get("reference_characters")
        need(isinstance(chars, dict) and set(chars) == set(cast), "reference appearance evidence required")
        ids = {b["shot_id"] for b in original["beats"]}
        for role, row in chars.items():
            fields(row, ("appearance", "evidence"), ("wardrobe",), label="reference character")
            text(row["appearance"])
            need(isinstance(row["evidence"], list) and row["evidence"] and set(row["evidence"]) <= ids, "invalid reference appearance evidence")
        plan["characters"] = copy.deepcopy(chars)
        plan["timeline_review"] = {"approved": False, "notes": ""}
    elif "reference_characters" in score:
        raise ValueError("Cinematic Atelier: reference character records only in reference mode")
    protected = []
    for i, (b, s, old) in enumerate(zip(beats, ctx["clock"]["segments"], plan["beats"])):
        duration = s["end_frame"] - s["start_frame"]
        n = fields(b["native"], ("set", "place", "do"), NATIVE_FIELDS, label="native beat")
        need(n["set"] in cat["set"], "unknown native set")
        place = n["place"]
        need(isinstance(place, dict) and set(place) <= set(cast), "unknown placed role")
        for role, coords in place.items():
            vector(coords, 3, label="actor placement")
        props, names = props_compile(n.get("props", []), cat["prop"], duration, fps)
        need(place or names, "scene needs a visible subject")
        acts = [action(x, set(place), duration, fps, names, mode, ports) for x in array(n["do"], 256, "actions")]
        need([x["at"] for x in acts] == sorted(x["at"] for x in acts), "actions must be ordered")
        native = copy.deepcopy(n)
        cues = native.pop("sound_cues", [])
        need(not cues or mode != "reference", "reference soundtrack cannot be redesigned")
        sound_rows = []
        allowed_sounds = set(sound_assets())
        for cue in array(cues, 128, "sound cues"):
            fields(cue, ("frame", "name", "gain", "reason"), label="sound cue")
            f = integer(cue["frame"], 0, duration - 1, "sound cue frame")
            need(cue["name"] in allowed_sounds, "unknown installed sound asset")
            number(cue["gain"], 0, 1, "sound gain")
            text(cue["reason"], "sound motivation")
            sound_rows.append([cue["name"], f / fps, cue["gain"]])
        if sound_rows:
            native["sfx"] = sound_rows
        native["do"] = acts
        native["props"] = props
        native["shots"] = [camera(sh["camera"], place, names, sh["frame"], fps) for sh in b["shots"]]
        native["creative_clock"] = True
        native.setdefault("life", [0, 0])
        need(isinstance(native["life"], list) and len(native["life"]) == 2, "invalid extras count")
        [integer(x, 0, 20, "extras count") for x in native["life"]]
        for k in ("motion", "facial", "articulation", "articulated", "physics", "outfit_assets", "wardrobe"):
            if k in native:
                need(isinstance(native[k], dict), "invalid " + k)
        need(not ("outfit_assets" in native and mode == "reference") and not ("wardrobe" in native and mode != "reference"), "wrong wardrobe contract for production mode")
        if mode == "reference":
            native["description"] = text(b.get("description"), "reference shot description")
        preserved = {k: copy.deepcopy(old[k]) for k in ("text", "shot_id", "start_frame", "end_frame") if k in old}
        plan["beats"][i] = {**preserved, **native, "review": {"visual": False, "notes": ""}}
        protected.append(copy.deepcopy(native))
        if "cinematic" in b:
            from cinematic_engine.config import resolve

            patch = fields(b["cinematic"], (), ("grade", "grade_adjust", "lighting", "camera"), label="creative cinematic settings")
            need("hdri" not in patch.get("lighting", {}), "creative score cannot select external HDRI path")
            resolve({}, patch)
            overrides[str(s["shot_id"])] = patch
    vfx_briefs = _place_vfx(vfx_briefs, plan, protected, ctx)
    from fabrication_engine.displays import validate_plan

    validate_plan(plan, ctx["clock"])
    from .requirements import bind

    bindings = bind(requirement_rows, plan, ctx["clock"], ctx["catalog"])
    check_content_declarations(requirement_rows, bindings, plan, ctx["clock"])
    check_content_edits(bindings, transitions)
    if bindings:
        plan["requirement_bindings"] = copy.deepcopy(bindings)
    else:
        plan.pop("requirement_bindings", None)
    return plan, {
        "requirement_bindings": bindings,
        "vfx_briefs": vfx_briefs,
        "breakdown_sha256": score["breakdown_sha256"],
        "style_profile_id": score["style_profile_id"],
        "timebase_ref": timebase_ref,
        "registry_sha256": ctx.get("registry_sha256") or registry_catalog.sha256_for_stage("direction", max_bytes=4096),
        "schema": SCHEMA,
        "source_token": ctx["source_token"],
        "clock": ctx["clock"],
        "mode": mode,
        "score": copy.deepcopy(score),
        "ledger": ledger,
        "shots": shots,
        "transitions": transitions,
        "protected_beats": protected,
        "cast": copy.deepcopy(cast),
        "cinematic_overrides": overrides,
        "sound_design": sound,
        "audio_bridges": bridges,
        "status": "draft_requires_review",
        "limits": "Source anchoring, capability checks and native bake are not creative or Blender render acceptance. Segment boundaries remain native.",
    }


def native_bake(d, plan, ctx):
    from reference_engine.runtime import get_story_adapter, load_scene_plan

    fps = ctx["clock"]["fps"]
    result = []
    adapter = get_story_adapter()
    if adapter is None:
        load_scene_plan(d, plan)
        for i, s in enumerate(ctx["clock"]["segments"]):
            length = s["end_frame"] - s["start_frame"]
            expected = [round(sh["at"] * fps) for sh in plan["beats"][i]["shots"]]
            result.append({"beat": i, "frames": length, "cuts": expected, "motion_issues": [], "physics_issues": [], "backend": "native_scene_plan"})
        return result
    if ctx["mode"] == "reference":
        _, _, _, build = adapter.load_clip(d, plan)
    else:
        build = adapter.build_script_beats(d, plan, ctx)
    for i, s in enumerate(ctx["clock"]["segments"]):
        scene = build(i)
        data = scene.bake(fps)
        length = s["end_frame"] - s["start_frame"]
        need(len(data["frames"]) == length, "native bake changed clock")
        expected = [round(sh["at"] * fps) for sh in plan["beats"][i]["shots"]]
        actual = [n for n, f in enumerate(data["frames"]) if n == 0 or f["cut"] != data["frames"][n - 1]["cut"]]
        need(actual == expected, "native camera cut clock differs from authored score")
        result.append(
            {
                "beat": i,
                "frames": length,
                "cuts": actual,
                "motion_issues": data.get("motion_report", {}).get("issues", []),
                "physics_issues": data.get("physics_report", {}).get("issues", []),
            }
        )
    return result


def _encode_evidence_image(img_path, max_edge, fmt="JPEG"):
    from PIL import Image

    with Image.open(img_path) as im:
        im = im.convert("RGB")
        if max(im.size) > max_edge:
            im.thumbnail((max_edge, max_edge))
        buf = io.BytesIO()
        if fmt == "PNG":
            im.save(buf, format="PNG")
            mime = "image/png"
        else:
            im.save(buf, format="JPEG", quality=92)
            mime = "image/jpeg"
    return mime, base64.b64encode(buf.getvalue()).decode("ascii")


def model_score(
    d,
    ctx,
    endpoint,
    model,
    key_env=None,
    allow_external=False,
    images=False,
    *,
    evidence_max_edge=DEFAULT_EVIDENCE_MAX_EDGE,
    evidence_format="JPEG",
    role=None,
):
    need(allow_external is True and bool(model), "explicit model and external authorization required")
    need(ctx["mode"] == "script" or images, "reference/hybrid creative direction needs visual evidence authorization")
    need(type(evidence_max_edge) is int and MIN_EVIDENCE_MAX_EDGE <= evidence_max_edge <= MAX_EVIDENCE_MAX_EDGE, "evidence_max_edge must be in [480, 2048]")
    need(evidence_format in ("JPEG", "PNG"), "evidence_format must be JPEG or PNG")

    from studio_core.model_client import request_model

    registry_payload = registry_catalog.for_stage("direction", role=role, max_bytes=4096)
    prompt = _inject_registry_contract(registry_payload)

    if not images:
        content = [{"type": "text", "text": json.dumps(ctx, ensure_ascii=False)}]
        return request_model(endpoint, model, key_env, [{"role": "system", "content": prompt}, {"role": "user", "content": content}], allow_egress=allow_external)

    need(ctx["mode"] != "script", "script has no reference images")
    d = Path(d)
    ref = d
    if ctx["mode"] == "hybrid":
        from reference_engine.common import project

        ref = project(read(d / "production.json")["visual_project"])
    m = read(ref / "reference.json")
    shots = list(m["shots"])
    evidence = read(ref / "production_evidence/evidence.json")
    hashes = evidence["image_hashes"]
    batches = partition_shot_batches(shots, window=BATCH_WINDOW, overlap=BATCH_OVERLAP)
    rolling_state = {"active_facts": [], "open_threads": [], "screen_positions": {}, "motifs": []}
    used = []
    merged_result = None

    for batch_idx, (start, end, batch_shots) in enumerate(batches):
        ctx_batch = {**ctx, "batch": {"index": batch_idx, "total": len(batches), "shot_slice": [start, end], "rolling_state": rolling_state}}
        content = [{"type": "text", "text": json.dumps(ctx_batch, ensure_ascii=False)}]
        for shot in batch_shots:
            e = shot["evidence"][len(shot["evidence"]) // 2]
            p = (ref / e["path"]).resolve()
            need(p.is_relative_to(ref.resolve()) and digest(p) == hashes[e["path"]], "reference image changed")
            used.append((p, hashes[e["path"]]))
            mime, encoded = _encode_evidence_image(p, evidence_max_edge, fmt=evidence_format)
            content.extend(
                [
                    {"type": "text", "text": "Source shot " + str(shot["id"]) + " evidence; interpret cautiously."},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
                ]
            )
        batch_res = request_model(endpoint, model, key_env, [{"role": "system", "content": prompt}, {"role": "user", "content": content}], allow_egress=allow_external)
        if merged_result is None:
            merged_result = copy.deepcopy(batch_res)
        else:
            # Keep non-overlapping tail of overlapping window during deterministic merge
            if isinstance(batch_res, dict) and isinstance(batch_res.get("beats"), list) and isinstance(merged_result.get("beats"), list):
                existing_len = len(merged_result["beats"])
                for idx, beat in enumerate(batch_res["beats"]):
                    abs_idx = start + idx
                    if abs_idx >= existing_len:
                        merged_result["beats"].append(copy.deepcopy(beat))
        if isinstance(batch_res, dict) and isinstance(batch_res.get("rolling_state"), dict):
            rolling_state = copy.deepcopy(batch_res["rolling_state"])

    need(all(digest(p) == h for p, h in used), "reference images changed during request")
    return merged_result


def apply(d, score=None, brief="", endpoint=None, model=None, key_env=None, allow_external=False, images=False, clock=None, revise=None, *, _precommit=None):
    d = Path(d)
    mode = workflow.mode(d)
    p = path(d, mode)
    record = d / "creative_direction.json"
    with workflow.lock(d):
        need(not (d / "release.json").exists(), "Released production is immutable; create a new production")
        original = read(p)
        sig = digest(p)
        ctx = source_context(d, clock, brief)
        if record.exists():
            need(revise is not None, "existing creative direction requires scoped revision")
        else:
            need(revise is None, "no creative direction to revise")
        if any(b.get("review", {}).get("visual") for b in original["beats"]):
            from production_engine import kernel as unified_kernel

            allowed = bool(_precommit is not None and revise is not None and unified_kernel.enrolled(d) and "progressive" in unified_kernel.load(d)[0]["contract"] and not (d / "release.json").exists())
            need(allowed, "approved direction cannot be silently replaced; create a revised production")
        if score is None:
            score = model_score(d, ctx, endpoint, model, key_env, allow_external, images)
            if isinstance(score, dict):
                # The system binds the artifacts; a model is never asked to be trusted with digests.
                score.update(copy.deepcopy(ctx["bindings"]))
        plan, report = compile_score(score, ctx, original)
        if report["sound_design"]["music"] == "provided":
            need(any(f.is_file() for f in (d / "audio").glob("music.*")), "provided music is not installed in project audio folder")
        if revise is not None:
            prev = read(record)
            for old, expected in zip(original["beats"], prev["protected_beats"]):
                for k in ("motion", "physics", "articulated", "articulation", "actor_keys", "wardrobe", "outfit_assets", "sfx"):
                    need(not old.get(k) or k in expected, "revision would discard separately authored " + k + "; create a revised job")
            indices = set(revise)
            need(indices and all(type(i) is int and 0 <= i < len(plan["beats"]) for i in indices), "invalid revision scope")
            rebinding = "binding" not in prev                      # recorded before references were authoritative
            for k in ("source_token", "cast", "canon", "dossiers", "initial_knowledge", "initial_states", "approach", "treatment", "reference_characters", "sound_design", "retimes", "audio_bridges", "visual_edits") + (() if rebinding else ("breakdown_sha256", "style_profile_id", "timebase_ref")):
                need(prev["score"].get(k) == score.get(k), "revision changed protected " + k)
            previous = {r["id"]: r for r in prev.get("requirement_bindings", [])}
            current = {r["id"]: r for r in report.get("requirement_bindings", [])}
            for key in previous.keys() | current.keys():
                if previous.get(key) != current.get(key):
                    affected = {span["beat"] for row in (previous.get(key), current.get(key)) if row for span in row["spans"]}
                    need(affected <= indices, "requirement revision outside its scope: " + key)
            for i, (a, b) in enumerate(zip(prev["score"]["beats"], score["beats"])):
                if i not in indices:
                    need(a == b and prev["protected_beats"][i] == report["protected_beats"][i], "revision changed outside its scope")
            need([e for e in prev["score"]["events"] if e["beat"] not in indices] == [e for e in score["events"] if e["beat"] not in indices], "revision changed protected continuity events")
            report["revision"] = {"previous_sha256": digest(record), "beats": sorted(indices)}
        else:
            need(not any(any(b.get(k) for k in ("motion", "physics", "articulated", "articulation", "actor_keys", "wardrobe", "outfit_assets", "props")) for b in original["beats"]), "merge existing advanced authoring explicitly before creative direction")
        if _precommit is not None:
            _precommit(plan, report)
        report["binding"] = copy.deepcopy(ctx["bindings"])
        report["native_bake"] = native_bake(d, plan, ctx)
        report["provider"] = "authorized_model" if endpoint else "authored_score"
        report["knowledge_ids"] = [c["id"] for c in ctx["knowledge"]]
        need(digest(p) == sig and source_context(d, clock, brief, catalog=ctx["catalog"])["source_token"] == ctx["source_token"], "source changed during direction")
        from cinematic_engine.config import load_document, merge, resolve

        cp = d / "cinematic.json"
        cine = load_document(cp)
        if revise is not None:
            verify(d, ctx["clock"])
            cine = copy.deepcopy(prev["base_cinematic"])
        report["base_cinematic"] = copy.deepcopy(cine)
        cine = copy.deepcopy(cine)
        for sid, patch in report["cinematic_overrides"].items():
            cine["shots"][sid] = merge(cine["shots"].get(sid, {}), patch)
            resolve(cine["defaults"], cine["shots"][sid])
        invalidated = [d / n for n in ("approval.json", "script_approval.json")] if revise is not None else []
        sealed = d / binding.BREAKDOWN_NAME
        prior = {f: f.read_bytes() if f.exists() else None for f in (p, record, cp, sealed, *invalidated)}
        try:
            if report["cinematic_overrides"] or revise is not None and prev["cinematic_overrides"]:
                write(cp, cine)
            write(p, plan)
            binding.write(d, binding.current(d, mode, ctx["clock"]))
            write(record, report)
            for f in invalidated:
                f.unlink(missing_ok=True)
        except BaseException:
            for f, v in prior.items():
                if v is None:
                    f.unlink(missing_ok=True)
                else:
                    f.write_bytes(v)
            raise
        return {"direction": str(record), "beats": len(plan["beats"]), "shots": len(report["shots"]), "transitions": len(report["transitions"]), "review_required": True}


def verify(d, clock=None):
    d = Path(d)
    record = d / "creative_direction.json"
    if not record.is_file():
        return None
    doc = read(record)
    ctx = source_context(d, clock, catalog=[])
    need(doc["source_token"] == ctx["source_token"] and doc["clock"] == ctx["clock"], "creative source/clock changed")
    need(doc.get("binding") == ctx["bindings"], "the breakdown, style or clock this direction was bound to has changed; revise the direction to rebind it")
    plan = read(path(d, ctx["mode"]))
    need(plan["cast"] == doc["cast"], "creative cast changed")
    if ctx["mode"] == "reference":
        need(plan["characters"] == doc["score"]["reference_characters"], "creative reference character evidence changed")
    if doc["cinematic_overrides"]:
        from cinematic_engine.config import load_document, merge

        cine = load_document(d / "cinematic.json")
        for sid, patch in doc["cinematic_overrides"].items():
            need(sid in cine["shots"] and merge(cine["shots"][sid], patch) == cine["shots"][sid], "creative cinematic direction changed")
    need(len(plan["beats"]) == len(doc["protected_beats"]), "creative beat count changed")
    for i, (b, expected) in enumerate(zip(plan["beats"], doc["protected_beats"])):
        for k, v in expected.items():
            need(b.get(k) == v, "creative " + k + " changed in beat " + str(i) + "; revise direction explicitly")
    need(doc["sound_design"] == sound_design(doc["score"], ctx["mode"]), "creative sound design changed")
    need(doc.get("audio_bridges", []) == audio_edit.compile_bridges(doc["score"], ctx), "creative audio bridge evidence changed")
    shots, trans = sequence.compile_shots(doc["score"], ctx)
    need(shots == doc["shots"] and trans == doc["transitions"] and narrative.analyze(doc["score"], ctx, shots) == doc["ledger"], "creative evidence changed")
    check_editorial_captions(trans, doc["sound_design"], plan)
    from fabrication_engine.displays import validate_plan

    validate_plan(plan, ctx["clock"])
    from .requirements import bind

    bindings = bind(doc["score"]["requirements"], plan, ctx["clock"])
    check_content_edits(bindings, trans)
    need(bindings == doc.get("requirement_bindings", []) == plan.get("requirement_bindings", []), "required feature dependencies changed; revise direction explicitly")
    return doc
