"""Pinned Show Masters: immutable, script-free ``.blend`` assets an episode links read-only.

A master is named by its content digest. The digest is checked before and after
every job, so a master that changes under a running build or render stops it
with ``ERR_MASTER_DRIFT`` and never reaches a receipt.

:func:`pack` and :func:`audit` run inside Blender; everything else is plain files.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio_core import wire
from studio_core.io import IntegrityError, safe_file, sha256_file

HEIGHT_TOLERANCE_M = 0.01


class MasterDriftError(IntegrityError):
    default_code = "ERR_MASTER_DRIFT"


def pin(root: Path | str, shots: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """``{subject_id: {"path", "sha256"}}`` for every master the shots link, verified now."""
    pins: dict[str, dict[str, str]] = {}
    for shot in shots:
        for master in shot.get("masters", ()):
            row = {"path": master["path"], "sha256": master["sha256"]}
            previous = pins.setdefault(master["subject_id"], row)
            if previous["sha256"] != row["sha256"]:
                raise MasterDriftError(f"subject {master['subject_id']!r} is pinned to two different masters")
    check(root, pins)
    return pins


def check(root: Path | str, pins: dict[str, dict[str, str]]) -> dict[str, str]:
    """``{subject_id: "sha256:..."}`` for the receipt, or ``ERR_MASTER_DRIFT``."""
    out = {}
    for subject, row in sorted(pins.items()):
        try:
            actual = sha256_file(safe_file(root, row["path"]))
        except Exception as exc:  # a missing or redirected file is drift too
            raise MasterDriftError(f"master for {subject!r} cannot be read: {row['path']}") from exc
        if actual != row["sha256"]:
            raise MasterDriftError(f"master for {subject!r} changed: {row['path']}",
                                   details={"expected": row["sha256"], "actual": actual})
        out[subject] = "sha256:" + actual
    return out


def verify_show(root: Path | str, manifest: dict[str, Any],
                heights: dict[str, float] | None = None) -> dict[str, str]:
    """Verify a ``studio-show-masters/v1`` set: names, digests and actor heights."""
    wire.validate(wire.SHOW_MASTERS_SCHEMA, manifest)
    rows = manifest["masters"]
    if len({r["id"] for r in rows}) != len(rows):
        raise MasterDriftError("duplicate master id")
    for row in rows:
        if Path(row["path"]).name != f"{row['sha256']}.blend":
            raise MasterDriftError(f"master {row['id']!r} is not stored under its digest")
    out = check(root, {r["id"]: {"path": r["path"], "sha256": r["sha256"]} for r in rows})
    for row in rows:
        if row["kind"] != "actor" or heights is None:
            continue
        measured = heights.get(row["id"])
        if row["height_m"] is None or measured is None or abs(measured - row["height_m"]) > HEIGHT_TOLERANCE_M:
            raise MasterDriftError(f"actor {row['id']!r} height {measured} differs from show_view {row['height_m']}")
    return out


def pack_show(root: Path | str, shots: list[dict[str, Any]], view: Any, stage: Path | str,
              pack_one) -> dict[str, Any] | None:
    """Kit proof: pack every master the shots link into ``stage/masters/`` and describe the set.

    ``pack_one(source, sha256, out_dir)`` returns the worker receipt. An actor whose height differs
    from ``show_view["identity.height_m.<id>"]`` by more than 1 cm is refused; an undeclared height
    is recorded as measured, for the owner to lock.
    """
    cited: dict[tuple[str, str], dict[str, str]] = {}
    for shot in shots:
        for master in shot.get("masters", ()):
            cited[("actor", master["subject_id"])] = master
        if shot.get("world"):
            world = shot["world"]
            cited[("set", world["collection"])] = world
    if not cited:
        return None
    view = view if isinstance(view, dict) else {}
    folder = Path(stage) / "masters"
    rows, heights, notes = [], {}, []
    for (kind, name), source in sorted(cited.items()):
        receipt = pack_one(safe_file(root, source["path"]), source["sha256"], folder)
        declared = view.get(f"identity.height_m.{name}") if kind == "actor" else None
        measured = receipt["height_m"]
        if kind == "actor":
            heights[name] = measured
        rows.append({"id": name, "kind": kind, "path": f"masters/{receipt['sha256']}.blend",
                     "sha256": receipt["sha256"],
                     "height_m": (measured if declared is None else declared) if kind == "actor" else None})
        notes.append({"id": name, "source_sha256": source["sha256"], "removed_texts": receipt["removed_texts"],
                      "removed_drivers": receipt["removed_drivers"], "measured_height_m": measured,
                      "height_declared": declared is not None})
    manifest = {"schema": wire.SHOW_MASTERS_SCHEMA, "show": str(view.get("show") or "unnamed"), "masters": rows}
    verify_show(stage, manifest, heights)
    return {"manifest": manifest, "notes": notes}


def _scripted_drivers(bpy):
    """Every ``(owner, animation data, driver curve)`` that would evaluate Python, each curve once.

    Shape keys and node trees are reachable both through their owner and through their own ``bpy.data``
    collection, so curves are de-duplicated by identity.
    """
    seen: set[int] = set()
    for name in dir(bpy.data):
        collection = getattr(bpy.data, name)
        if name.startswith("_") or name in ("bl_rna", "rna_type") or not hasattr(collection, "values"):
            continue
        try:
            blocks = list(collection.values())
        except TypeError:                       # plain structs also expose values(); they hold no ID blocks
            continue
        for block in blocks:
            for owner in (block, getattr(block, "shape_keys", None), getattr(block, "node_tree", None)):
                data = getattr(owner, "animation_data", None)
                for curve in list(getattr(data, "drivers", ()) or ()):
                    key = curve.as_pointer() if hasattr(curve, "as_pointer") else id(curve)
                    if curve.driver.type == "SCRIPTED" and key not in seen:
                        seen.add(key)
                        yield owner, data, curve


def audit(bpy) -> None:
    """Refuse a loaded file that carries text blocks or Python-expression drivers."""
    texts = [t.name for t in bpy.data.texts]
    drivers = sorted({f"{owner.name}:{curve.data_path}" for owner, _, curve in _scripted_drivers(bpy)})
    if texts or drivers:
        raise MasterDriftError("a show master may not carry scripts",
                               details={"texts": texts, "scripted_drivers": drivers})


def pack(bpy, directory: Path | str) -> dict[str, Any]:
    """Strip scripts, pack textures and save the open file under its own digest.

    Removed drivers are listed so the owner can see what stopped moving (twist
    helpers, foot roll and pose correctives are the usual ones).
    """
    removed_texts = [t.name for t in bpy.data.texts]
    for text in list(bpy.data.texts):
        bpy.data.texts.remove(text)
    removed_drivers = []
    for owner, data, curve in list(_scripted_drivers(bpy)):
        removed_drivers.append(f"{owner.name}:{curve.data_path}")
        data.drivers.remove(curve)
    bpy.ops.file.pack_all()
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / ".packing.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(staging), copy=True, compress=True)
    digest = sha256_file(staging)
    final = folder / f"{digest}.blend"
    if final.exists():
        staging.unlink()
    else:
        staging.replace(final)
    audit(bpy)
    return {"path": str(final), "sha256": digest, "removed_texts": removed_texts,
            "removed_drivers": sorted(removed_drivers)}
