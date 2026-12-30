"""``Studio-RSI`` duel runner: triage, measurement from the renders themselves, and the duel kit.

The owner (or a render job) supplies file paths. Everything that can be measured from those files
(clipping, brightness, loudness, peaks, reel features, digests) is measured here and overrides
whatever the manifest claims.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from audio_tools import linked_master as LM
from production_engine.memory import champions as C
from production_engine.memory import governance as G
from production_engine.memory import trials as T
from production_engine.memory.ledger import Ledger
from studio_core.io import (GateFailureError, SchemaError, canonical_sha256, read_json_strict, safe_file,
                            sha256_file)
from studio_registry import params as P

DUEL_SCHEMA = "studio-duel/v1"
DEFECT_SYMPTOMS = frozenset({"crash", "missed_intent", "contact_gap"})
# (department, symptom) -> (the one parameter to try, relative step)
FINISH_SYMPTOMS: dict[tuple[str, str], tuple[str, float]] = {
    ("lighting", "flat"): ("lighting.rim_gain", 1.1),
    ("lighting", "harsh_shadows"): ("lighting.fill_ratio_mult", 0.9),
    ("look_comp", "bloom_too_strong"): ("look_comp.bloom_thresh", 1.1),
    ("look_comp", "hard_terminator"): ("look_comp.terminator_softness", 1.1),
    ("linework", "lines_too_thin"): ("linework.width_mult", 1.1),
    ("linework", "lines_too_heavy"): ("linework.width_mult", 0.9),
    ("camera", "tight_headroom"): ("camera.headroom_bias", 1.05),
    ("camera", "abrupt_moves"): ("camera.ease_curve", 1.15),
    ("motion", "floaty"): ("motion.settle_damping", 1.1),
    ("motion", "stiff"): ("motion.overshoot", 1.15),
    ("vfx", "dust_heavy"): ("vfx.dust_density_mult", 0.85),
    ("vfx", "flash_weak"): ("vfx.flash_gain", 1.1),
    ("audio", "dialogue_buried"): ("audio.music_duck_db", 1.1),
    ("audio", "pumping"): ("audio.duck_release_ms", 1.25),
}


# ---- triage -------------------------------------------------------------------------------------
def triage(ledger: Ledger, scope: Mapping[str, str], *, owner_request: str | None = None,
           office: C.Office | None = None) -> dict[str, Any]:
    """Defects go to bug fixes and never become trials; recurring finish symptoms propose one change."""
    defects: list[dict[str, Any]] = []
    episodes: dict[str, set[str]] = {}
    for ident, event in sorted(ledger.events("evidence").items()):
        payload = event["payload"]
        if payload.get("type") == "run_evidence":
            for row in payload["rows"]:
                measured = row.get("measured") if isinstance(row.get("measured"), dict) else {}
                gap = measured.get("max_gap_m")
                if isinstance(gap, (int, float)) and gap * 1000 > G.MAX_CONTACT_GAP_MM:
                    defects.append({"intent": row["intent"], "defect": "contact_gap", "gap_mm": gap * 1000})
                elif row["status"] != "gap" and (row["status"] == "missing" or row.get("verified") is False):
                    defects.append({"intent": row["intent"], "defect": "missed_intent"})
        elif payload.get("type") == "feedback":
            if payload["symptom"] in DEFECT_SYMPTOMS:
                defects.append({"show": payload["show"], "episode": payload["episode"],
                                "defect": payload["symptom"]})
            elif all(payload[k] == scope[k] for k in ("show", "department", "medium", "engine")):
                episodes.setdefault(payload["symptom"], set()).add(payload["episode"])

    base = _champion_params(office or C.Office(ledger), scope)
    wanted = {s for s, eps in episodes.items() if len(eps) >= G.RECURRENCE_EPISODES}
    if owner_request:
        wanted.add(owner_request)
    proposals, unmapped = [], []
    for symptom in sorted(wanted):
        mapping = FINISH_SYMPTOMS.get((scope["department"], symptom))
        if mapping is None:
            unmapped.append(symptom)
            continue
        name, step = mapping
        spec = P.parameter(name)
        current = base.get(name, spec.default)
        value = round(min(spec.high, max(spec.low, current * step)), 4)
        row = {"symptom": symptom, "episodes": len(episodes.get(symptom, ())), "change": {name: value},
               "from": current}
        proposals.append({**row, "at_limit": True} if value == current else row)
    return {"scope": dict(scope), "defects": defects, "proposals": proposals, "unmapped": unmapped,
            "watching": {s: len(e) for s, e in sorted(episodes.items()) if s not in wanted}}


def _champion_params(office: C.Office, scope: Mapping[str, str]) -> dict[str, Any]:
    try:
        champion = office.champion(scope)
    except C.ChampionError as exc:
        if exc.code != "ERR_OWNER_UNENROLLED":
            raise
        return {}
    return dict(champion.release["params"]) if champion and champion.release else {}


# ---- measurement --------------------------------------------------------------------------------
def _rgb(path: Path) -> np.ndarray:
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0


def _luma(rgb: np.ndarray) -> np.ndarray:
    from look_engine.color import srgb_to_linear

    linear = np.asarray(srgb_to_linear(rgb), dtype=np.float32)
    return linear @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def image_features(paths: Sequence[Path]) -> list[float]:
    rows = []
    for path in paths:
        rgb = _rgb(path)
        y = _luma(rgb)
        high, low = rgb.max(axis=2), rgb.min(axis=2)
        edges = (np.abs(np.diff(y, axis=0))[:, :-1] + np.abs(np.diff(y, axis=1))[:-1, :]) > 0.05
        rows.append([y.mean(), y.std(), ((high - low) / np.maximum(high, 1e-6)).mean(),
                     rgb[..., 0].mean() - rgb[..., 2].mean(), edges.mean(), (y > 0.8).mean(), (y < 0.05).mean()])
    return [float(v) for v in np.mean(rows, axis=0)]


def _audio(path: Path) -> np.ndarray:
    data, rate = LM._read(path)
    if rate != LM.SR:
        raise SchemaError(f"{path.name}: duel audio must be 48,000 Hz")
    return LM._stereo(data)


def audio_features(paths: Sequence[Path]) -> list[float]:
    rows = []
    for path in paths:
        signal = _audio(path)
        mono = signal.mean(axis=1)
        rms = float(np.sqrt(np.mean(mono ** 2))) + 1e-9
        power = np.abs(np.fft.rfft(mono)) ** 2
        freq = np.fft.rfftfreq(len(mono), 1 / LM.SR)
        total = float(power.sum()) + 1e-20
        band = lambda lo, hi: float(power[(freq >= lo) & (freq < hi)].sum()) / total
        rows.append([20 * np.log10(rms), 20 * np.log10(float(np.abs(mono).max()) / rms + 1e-9),
                     float(np.log10((freq * power).sum() / total + 1.0)), band(0, 250), band(250, 4000),
                     band(4000, LM.SR)])
    return [float(v) for v in np.mean(rows, axis=0)]


def _files(base: Path, names: Sequence[str]) -> list[Path]:
    if not names:
        raise SchemaError("a duel side or reel setup needs at least one file")
    out = [safe_file(base, name) for name in names]
    missing = [p.name for p in out if not p.is_file()]
    if missing:
        raise SchemaError(f"missing render files: {missing[:5]}")
    return out


def _digest(paths: Sequence[Path]) -> str:
    return canonical_sha256([sha256_file(p) for p in paths])


def reel_from(base: Path, rows: Mapping[str, Any], department: str) -> dict[str, Any]:
    measure = audio_features if department == "audio" else image_features
    return {setup: {"mood": row["mood"], "features": measure(_files(base, row["files"]))}
            for setup, row in rows.items()}


def _side(base: Path, side: Mapping[str, Any], department: str) -> tuple[dict, list[Path], list[np.ndarray]]:
    files = _files(base, side["files"])
    measure = dict(side.get("measure") or {})
    lumas: list[np.ndarray] = []
    if department == "audio":
        signals = [_audio(p) for p in files]
        joined = np.concatenate(signals)
        measure["lufs"] = round(LM.integrated_loudness(joined), 3)
        measure["true_peak_dbtp"] = round(float(20 * np.log10(max(LM.true_peak(joined).max(), 1e-12))), 3)
    else:
        images = [_rgb(p) for p in files]
        measure["clipped_frac"] = float(max((im.max(axis=2) >= 254.5 / 255).mean() for im in images))
        lumas = [_luma(im).ravel() for im in images]
    return {"sha256": _digest(files), "measure": measure}, files, lumas


def damage(source: Path, target: Path) -> None:
    """An obviously broken copy, for catch items."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == ".wav":
        signal = _audio(source)
        limit = 0.08 * max(float(np.abs(signal).max()), 1e-6)
        LM.write_float32(target, np.clip(signal, -limit, limit) * 6.0)
        return
    from PIL import Image

    with Image.open(source) as image:
        rgb = image.convert("RGB")
        small = rgb.resize((max(1, rgb.width // 24), max(1, rgb.height // 24)), Image.BILINEAR)
        small.resize(rgb.size, Image.NEAREST).point(lambda v: int(255 * (v / 255) ** 1.8)).save(target)


def measure_duel(manifest_path: Path | str, work: Path | str) -> dict[str, Any]:
    """Read a ``studio-duel/v1`` manifest into trial inputs, plus the files behind every digest."""
    manifest_path, work = Path(manifest_path).resolve(), Path(work)
    base = manifest_path.parent
    doc = read_json_strict(manifest_path)
    if not isinstance(doc, dict) or doc.get("schema") != DUEL_SCHEMA \
            or set(doc) - {"schema", "scope", "change", "exposure_ev", "units", "catches", "reel"}:
        raise SchemaError(f"expected a {DUEL_SCHEMA} manifest")
    department = doc["scope"]["department"]
    files: dict[str, list[Path]] = {}
    units, champion_luma, challenger_luma = [], [], []
    for row in doc["units"]:
        unit = {k: row[k] for k in ("id", "setup_sha256", "kind", "tier")}
        unit["seconds"] = row.get("seconds", 0.0)
        for name, bucket in (("champion", champion_luma), ("challenger", challenger_luma)):
            unit[name], paths, lumas = _side(base, row[name], department)
            files[unit[name]["sha256"]] = paths
            bucket += lumas
        units.append(unit)
    unit_digests = set(files)
    catches = []
    for number, row in enumerate(doc["catches"]):
        clean = _files(base, row["files"])
        if _digest(clean) in unit_digests:
            raise SchemaError("catch items need their own renders; a unit's render would give its side away")
        broken = []
        for index, path in enumerate(clean):
            target = work / "catches" / f"{number:02d}_{index:04d}{path.suffix}"
            damage(path, target)
            broken.append(target)
        pair = {"clean_sha256": _digest(clean), "damaged_sha256": _digest(broken)}
        files[pair["clean_sha256"]], files[pair["damaged_sha256"]] = clean, broken
        catches.append(pair)
    ev = float(doc.get("exposure_ev", 0.0))
    if champion_luma:
        champion = float(np.median(np.concatenate(champion_luma)))
        challenger = float(np.median(np.concatenate(challenger_luma)))
        more = T.solve_exposure(champion, challenger)
        if more:
            raise GateFailureError(
                f"the challenger is {challenger / champion - 1:+.1%} in median brightness; render it again "
                f"with compensation.exposure_ev = {ev + more:+.4f}", code="ERR_BRIGHTNESS",
                details={"exposure_ev": round(ev + more, 4)})
    return {"scope": doc["scope"], "change": doc["change"], "exposure_ev": ev, "units": units,
            "catches": catches, "reel": reel_from(base, doc["reel"], department), "files": files}


def open_duel(office: C.Office, manifest_path: Path | str, out: Path | str, *,
              seed: str | None = None) -> dict[str, Any]:
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SchemaError(f"--out must be a new or empty folder: {out}")
    duel = measure_duel(manifest_path, out / "work")
    files = duel.pop("files")
    scope = duel.pop("scope")
    office.open_trial(scope, duel.pop("change"), seed=seed, **duel)
    return write_kit(office, scope, files, out / "kit")


def write_kit(office: C.Office, scope: Mapping[str, str], files: Mapping[str, list[Path]],
              folder: Path) -> dict[str, Any]:
    """Neutrally named copies and a self-contained picker page."""
    sheet = office.sheet(scope)
    folder.mkdir(parents=True, exist_ok=True)
    items = []
    for row in sheet["items"]:
        entry: dict[str, Any] = {"item": row["item"]}
        for side in "ab":
            names = []
            for index, source in enumerate(files[row[f"{side}_sha256"]]):
                name = f"{row['item']}_{side}_{index:04d}{source.suffix.lower()}"
                shutil.copyfile(source, folder / name)
                names.append(name)
            entry[side] = names
        items.append(entry)
    data = json.dumps({"trial": sheet["trial"], "items": items}).replace("<", "\\u003c")
    (folder / "index.html").write_text(_PICKER.replace("__DATA__", data), encoding="utf-8")
    return {"trial": sheet["trial"], "items": len(items), "picker": str(folder / "index.html")}


def record_picks(office: C.Office, scope: Mapping[str, str], path: Path | str) -> dict[str, Any]:
    doc = read_json_strict(path)
    if not isinstance(doc, dict) or set(doc) != {"trial", "session", "picks"}:
        raise SchemaError("a picks file holds trial, session and picks")
    found = office.current_trial(scope)
    if found is None or found[0] != doc["trial"]:
        raise SchemaError("these picks belong to another trial")
    for row in doc["picks"]:
        office.pick(scope, row["item"], row["choice"], session=doc["session"])
    return office.evaluate(scope)


_PICKER = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Blind duel</title><style>
body{font:16px system-ui,sans-serif;margin:0;padding:12px;background:#111;color:#eee}
.pair{display:flex;flex-wrap:wrap;gap:8px}.side{flex:1 1 320px}img,audio{width:100%}
button{font:inherit;padding:12px 20px;margin:8px 8px 0 0}</style>
<h1 id="head"></h1><div class="pair" id="pair"></div><div id="buttons"></div>
<script>
const DATA=__DATA__, KEY="duel-"+DATA.trial;
let saved=null; try{saved=JSON.parse(localStorage.getItem(KEY))}catch(e){}
const picks=saved?saved.picks:[], session=saved?saved.session:Date.now().toString(36)+Math.random().toString(36).slice(2,8);
function keep(){try{localStorage.setItem(KEY,JSON.stringify({session,picks}))}catch(e){}}
const el=(tag,props)=>Object.assign(document.createElement(tag),props);
let index=picks.length, timers=[];
function media(names){
  if(names[0].endsWith(".wav")) return el("audio",{controls:true,src:names[0]});
  const image=el("img",{src:names[0],alt:""});
  if(names.length>1){let n=0;timers.push(setInterval(()=>{image.src=names[n=(n+1)%names.length]},1000/24));}
  return image;
}
function show(){
  timers.forEach(clearInterval); timers=[];
  const head=document.getElementById("head"), pair=document.getElementById("pair"), bar=document.getElementById("buttons");
  pair.replaceChildren(); bar.replaceChildren();
  if(index>=DATA.items.length){head.textContent="Done";bar.append(el("button",{textContent:"Save picks",onclick:save}));save();return}
  const item=DATA.items[index];
  head.textContent="Item "+(index+1)+" of "+DATA.items.length+": which is better?";
  for(const side of ["a","b"]){const box=el("div",{className:"side",textContent:side.toUpperCase()});box.append(media(item[side]));pair.append(box)}
  for(const [label,choice] of [["A","a"],["B","b"],["No difference","none"]])
    bar.append(el("button",{textContent:label,onclick:()=>{picks.push({item:item.item,choice});keep();index++;show()}}));
  bar.append(el("button",{textContent:"Stop and save",onclick:save}));
}
function save(){
  const link=el("a",{download:"picks-"+session+".json",
    href:URL.createObjectURL(new Blob([JSON.stringify({trial:DATA.trial,session,picks})],{type:"application/json"}))});
  link.click();
}
show();
</script>
"""
