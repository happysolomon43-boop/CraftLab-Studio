"""Dual-schema handoff intake: legacy ``studio-handoff/v1`` staging and wire-bundle validation.

* ``studio-handoff/v1`` (``handoff_manifest.json``) keeps P12's exact 7-role validation and stops at
  ``G1_SCOPE_LOCK``.
* The wire bundle schema (``studio_core.wire.BUNDLE_SCHEMA``, ``manifest.json`` + ``COMPLETE.json``)
  is validated fail-closed here (package integrity, ``protocol.lock``, ``48 kHz`` clock, Studio Lock
  engine/Blender digests, read-only ``48 kHz`` takes) and then handed to the registered L9 bundle
  acceptor (``studio_pipeline.bundle_runner``) — production_engine never imports upward.

Strictly zero imports from any external companion repository. All bundle content is untrusted data:
``safe_file`` path boundaries, SHA-256 verification, identity/voice-cloning firewall, and
forbidden-transfer guards (``studio_core.wire``) apply to every file.
"""

from __future__ import annotations

import re
import shutil
import struct
from pathlib import Path
from typing import Any, Callable

from director_engine.creative.series_bible import SeriesBible
from production_engine.runtime import package_store
from studio_core.io import (
    GateFailureError,
    IntegrityError,
    PathSafetyError,
    SchemaError,
    read_json_strict,
    safe_file,
    sha256_file,
    studio_root,
    write_json_atomic,
)
from studio_core.types import need
from studio_core import wire

HANDOFF_SCHEMA = "studio-handoff/v1"
LEGACY_MANIFEST = "handoff_manifest.json"
BUNDLE_MANIFEST = "manifest.json"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ALLOWED_ROLE_KEYS = frozenset(
    {
        "intent",
        "screenplay",
        "master_script",
        "narrative_graph",
        "series_bible",
        "audio_cues",
        "anchor_pack",
    }
)


def _check_no_forbidden_imports(path: Path) -> None:
    try:
        wire.check_python_file(path)
    except wire.ForbiddenTransferError as exc:
        raise GateFailureError(
            f"Handoff bundle contains forbidden companion import in {path.name}",
            code="ERR_FORBIDDEN_TRANSFER",
            details=exc.details,
        ) from exc



def _check_identity_firewall(doc: Any, label: str) -> None:
    if isinstance(doc, dict):
        if doc.get("allow_face_likeness_from_parent") is True or doc.get("allow_voice_conditioning_on_parent") is True:
            raise GateFailureError(
                f"Handoff artifact {label} violates identity/voice-cloning firewall",
                code="ERR_FORBIDDEN_TRANSFER",
            )
        for k, v in doc.items():
            _check_identity_firewall(v, f"{label}.{k}")
    elif isinstance(doc, list):
        for idx, item in enumerate(doc):
            _check_identity_firewall(item, f"{label}[{idx}]")


def validate_handoff_bundle(bundle_dir: Path | str) -> dict[str, Any]:
    """Validate a ``studio-handoff/v1`` bundle fail-closed (schema, safe_file, SHA-256, firewall)."""
    root = Path(bundle_dir).resolve()
    need(root.is_dir(), f"Handoff bundle directory not found: {root}", exc=PathSafetyError)
    manifest_path = safe_file(root, LEGACY_MANIFEST)
    need(manifest_path.is_file(), "Handoff bundle missing handoff_manifest.json", exc=SchemaError)
    manifest = read_json_strict(manifest_path)
    need(isinstance(manifest, dict), "handoff_manifest.json must be a JSON object", exc=SchemaError)
    need(manifest.get("schema") == HANDOFF_SCHEMA, f"Unsupported handoff schema: {manifest.get('schema')!r}", exc=SchemaError)
    _check_identity_firewall(manifest, "handoff_manifest.json")

    files_spec = manifest.get("files")
    need(isinstance(files_spec, dict) and bool(files_spec), "handoff_manifest.json requires non-empty files map", exc=SchemaError)

    verified_files: dict[str, dict[str, Any]] = {}
    for role, meta in files_spec.items():
        need(isinstance(meta, dict), f"files[{role!r}] must be an object", exc=SchemaError)
        rel = str(meta.get("path") or "").strip()
        exp_sha = str(meta.get("sha256") or "").strip().lower()
        need(bool(rel), f"files[{role!r}] requires relative path", exc=SchemaError)
        need(bool(_SHA256_RE.fullmatch(exp_sha)), f"files[{role!r}] requires 64-hex sha256", exc=SchemaError)
        if Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise PathSafetyError(f"Unsafe handoff file path: {rel!r}")
        fp = safe_file(root, rel)
        need(fp.is_file() and not fp.is_symlink(), f"Handoff file missing or symlink: {rel!r}", exc=PathSafetyError)
        _check_no_forbidden_imports(fp)
        actual_sha = sha256_file(fp)
        if actual_sha != exp_sha:
            raise IntegrityError(
                f"Handoff file SHA-256 mismatch for {rel!r}",
                details={"role": role, "path": rel, "expected": exp_sha, "actual": actual_sha},
            )
        if fp.suffix.lower() == ".json":
            _check_identity_firewall(read_json_strict(fp), rel)
        verified_files[str(role)] = {"role": str(role), "path": rel, "sha256": actual_sha, "abs_path": fp}

    # Block any stray .py files attempting to sneak companion imports inside the bundle
    for child in sorted(root.rglob("*.py")):
        _check_no_forbidden_imports(child)

    # Validate series_bible if present and pin its digest
    sb_sha: str | None = None
    if "series_bible" in verified_files:
        sb_doc = read_json_strict(verified_files["series_bible"]["abs_path"])
        sb_sha = SeriesBible.from_dict(sb_doc).sha256()

    return {
        "schema": HANDOFF_SCHEMA,
        "bundle_dir": str(root),
        "manifest": manifest,
        "verified_files": verified_files,
        "series_bible_sha256": sb_sha,
        "master_script_ref": verified_files["master_script"]["path"] if "master_script" in verified_files else None,
        "staging_planes_active": list(manifest.get("staging_planes_active") or ()),
    }


def stage_handoff_bundle(
    bundle_dir: Path | str,
    project_dir: Path | str,
    *,
    mode: str = "series",
    cache_root: Path | str | None = None,
) -> dict[str, Any]:
    """Validate and stage immutable handoff bundle copies into ``project_dir``, stopping at G1 Scope Lock."""
    need(mode in ("script", "reference", "hybrid", "series"), f"Unsupported project mode: {mode!r}", exc=SchemaError)
    validated = validate_handoff_bundle(bundle_dir)
    proj = Path(project_dir).resolve()
    proj.mkdir(parents=True, exist_ok=True)
    c_root = Path(cache_root).resolve() if cache_root is not None else (studio_root() / "assets" / "cache" / "handoff_refs" / proj.name)

    staged: dict[str, str] = {}
    role_targets = {
        "intent": "production_intent.json",
        "screenplay": "screenplay.json",
        "master_script": "DIRECTORS_MASTER_SCRIPT.md",
        "narrative_graph": "narrative_graph.json",
        "series_bible": "series_bible.json",
        "audio_cues": "audio_cues.json",
    }

    for role, info in validated["verified_files"].items():
        src_p: Path = info["abs_path"]
        if role == "anchor_pack":
            c_root.mkdir(parents=True, exist_ok=True)
            dst_p = c_root / src_p.name
        elif role == "screenplay" and src_p.suffix.lower() in (".fountain", ".txt", ".md"):
            dst_p = proj / f"screenplay{src_p.suffix.lower()}"
        else:
            dst_name = role_targets.get(role, f"handoff_assets/{info['path']}")
            dst_p = proj / dst_name
            dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_p, dst_p)
        staged[role] = str(dst_p)

    # Save handoff receipt and production.json stopping cleanly at G1 Scope Lock
    receipt = {
        "schema": HANDOFF_SCHEMA,
        "gate_stop": "G1_SCOPE_LOCK",
        "mode": mode,
        "source_bundle_sha256": sha256_file(Path(validated["bundle_dir"]) / "handoff_manifest.json"),
        "series_bible_sha256": validated["series_bible_sha256"],
        "master_script_ref": validated["master_script_ref"],
        "staging_planes_active": validated["staging_planes_active"],
        "staged_roles": sorted(staged.keys()),
        "files_sha256": {k: v["sha256"] for k, v in validated["verified_files"].items()},
    }
    write_json_atomic(proj / "handoff_receipt.json", receipt, sort_keys=True)
    prod_cfg: dict[str, Any] = {
        "schema": 1,
        "mode": mode,
        "gate": "G1_SCOPE_LOCK",
        "handoff_schema": HANDOFF_SCHEMA,
        "handoff_manifest_sha256": receipt["source_bundle_sha256"],
    }
    if validated["series_bible_sha256"] is not None:
        prod_cfg["series_bible_sha256"] = validated["series_bible_sha256"]
    write_json_atomic(proj / "production.json", prod_cfg, sort_keys=True)
    return {
        "project_dir": str(proj),
        "gate_stop": "G1_SCOPE_LOCK",
        "mode": mode,
        "series_bible_sha256": validated["series_bible_sha256"],
        "staged": staged,
        "receipt": receipt,
    }


# ---------------------------------------------------------------------------
# P13.0 — Wire bundle (``manifest.json`` + ``COMPLETE.json``) validation & schema dispatch
# ---------------------------------------------------------------------------

_SINGLETON_ROLES = ("intent_ledger", "studio_lock", "show_view")
_OPTIONAL_SINGLETON_ROLES = ("stems_timing", "known_gaps", "anchor_pack", "direction")
_BundleAcceptor = Callable[..., dict[str, Any]]
_BUNDLE_ACCEPTOR: list[_BundleAcceptor] = []


def register_bundle_acceptor(fn: _BundleAcceptor) -> None:
    """Register the L9 bundle acceptor (``studio_pipeline.bundle_runner.accept_bundle``); replaces any prior."""
    _BUNDLE_ACCEPTOR[:] = [fn]


def read_wav_header(path: Path | str) -> dict[str, Any]:
    """Parse a RIFF/WAVE ``fmt `` + ``data`` header (PCM, IEEE float, or EXTENSIBLE) with stdlib only."""
    p = Path(path)
    with open(p, "rb") as fh:
        head = fh.read(12)
        need(len(head) == 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE", f"Not a RIFF/WAVE file: {p.name}", exc=SchemaError)
        fmt: dict[str, Any] | None = None
        data_bytes: int | None = None
        while True:
            ch = fh.read(8)
            if len(ch) < 8:
                break
            cid, size = ch[:4], struct.unpack("<I", ch[4:])[0]
            if cid == b"fmt ":
                body = fh.read(size)
                need(len(body) >= 16, f"Truncated fmt chunk: {p.name}", exc=SchemaError)
                tag, channels, rate, _byte_rate, block_align, bits = struct.unpack("<HHIIHH", body[:16])
                if tag == 0xFFFE and len(body) >= 26:
                    tag = struct.unpack("<H", body[24:26])[0]
                fmt = {"format_tag": tag, "channels": channels, "sample_rate": rate, "block_align": block_align, "bits": bits}
            elif cid == b"data":
                data_bytes = size
                break
            else:
                fh.seek(size + (size & 1), 1)
    need(fmt is not None and data_bytes is not None, f"WAV missing fmt/data chunk: {p.name}", exc=SchemaError)
    assert fmt is not None and data_bytes is not None
    fmt["frames"] = data_bytes // max(1, fmt["block_align"])
    return fmt


def _role_files(manifest: dict[str, Any], role: str) -> list[dict[str, Any]]:
    return [f for f in manifest["files"] if f["role"] == role]


def validate_wire_bundle(
    bundle_dir: Path | str,
    *,
    verify_studio_lock: bool = True,
    engine_subtree_fn: Callable[[], str] | None = None,
    blender_digest_fn: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """Validate a wire bundle fail-closed and return its verified description.

    Checks (in order): ``COMPLETE.json`` package integrity (``None`` -> ``ERR_PACKAGE_INCOMPLETE``;
    mutation / extra file -> ``IntegrityError``), strict manifest schema, exact manifest <-> package
    listing, ``protocol`` == ``protocol.lock`` digest (``ERR_PROTOCOL_DRIFT``), ``48 kHz`` sample clock
    (``ERR_CLOCK``), zero code files (``ERR_FORBIDDEN_TRANSFER``), role cardinality, nested wire schemas,
    Studio Lock engine-subtree / Blender digests (``ERR_STUDIO_DRIFT`` / ``ERR_BLENDER_DRIFT``),
    ``48,000 Hz`` takes (``ERR_TAKE_RATE``), and ``must``-priority gaps (``ERR_MUST_GAP``).
    """
    root = Path(bundle_dir).resolve()
    need(root.is_dir(), f"Bundle directory not found: {root}", exc=PathSafetyError)
    complete = package_store.open_package(root)
    if complete is None:
        raise SchemaError("Bundle package incomplete (COMPLETE.json absent)", code="ERR_PACKAGE_INCOMPLETE")
    pkg_sha = {e["path"]: e["sha256"] for e in complete["files"]}

    manifest_path = safe_file(root, BUNDLE_MANIFEST)
    manifest = wire.validate(wire.BUNDLE_SCHEMA, read_json_strict(manifest_path))
    _check_identity_firewall(manifest, BUNDLE_MANIFEST)

    listed: dict[str, dict[str, Any]] = {}
    for entry in manifest["files"]:
        rel = entry["path"]
        need(rel not in listed, f"Duplicate bundle file entry {rel!r}", exc=SchemaError)
        safe_file(root, rel)
        listed[rel] = entry
    expected_set = set(listed) | {BUNDLE_MANIFEST}
    if set(pkg_sha) != expected_set:
        raise IntegrityError(
            "Bundle manifest files do not exactly match the published package",
            code="ERR_PACKAGE_EXTRA",
            details={"unlisted": sorted(set(pkg_sha) - expected_set), "missing": sorted(expected_set - set(pkg_sha))},
        )
    for rel, entry in listed.items():
        if pkg_sha[rel] != entry["sha256"]:
            raise IntegrityError(f"Bundle file SHA-256 mismatch for {rel!r}", code="ERR_PACKAGE_INTEGRITY")
        if Path(rel).suffix.lower() in (".py", ".pyc", ".pyw", ".so", ".dll", ".sh", ".blend1"):
            raise GateFailureError(f"Code file in bundle (data crosses; code never crosses): {rel}", code="ERR_FORBIDDEN_TRANSFER")

    lock_sha = wire.verify_protocol_lock()
    if manifest["protocol"] != lock_sha:
        raise IntegrityError(
            "Bundle protocol digest differs from studio_core/wire/protocol.lock",
            code="ERR_PROTOCOL_DRIFT",
            details={"bundle": manifest["protocol"], "studio": lock_sha},
        )
    num, den = manifest["fps"]
    need(manifest["frames"] > 0 and all(v > 0 for v in manifest["resolution"]), "Bundle frames/resolution must be positive", exc=SchemaError)
    if manifest["samples"] != wire.samples_for(manifest["frames"], (num, den)):
        raise SchemaError(
            f"Bundle samples {manifest['samples']} != (frames*48000*den)//num",
            code="ERR_CLOCK",
            details={"expected": wire.samples_for(manifest["frames"], (num, den))},
        )

    for role in _SINGLETON_ROLES:
        need(len(_role_files(manifest, role)) == 1, f"Bundle requires exactly one {role!r} file", exc=SchemaError)
    for role in _OPTIONAL_SINGLETON_ROLES:
        need(len(_role_files(manifest, role)) <= 1, f"Bundle allows at most one {role!r} file", exc=SchemaError)

    docs: dict[str, Any] = {}
    for rel in listed:
        if rel.lower().endswith(".json"):
            doc = read_json_strict(safe_file(root, rel))
            _check_identity_firewall(doc, rel)
            docs[rel] = doc

    ledger_rel = _role_files(manifest, "intent_ledger")[0]["path"]
    ledger = wire.validate(wire.INTENT_LEDGER_SCHEMA, docs[ledger_rel])
    ids = [i["id"] for i in ledger["intents"]]
    need(len(ids) == len(set(ids)), "Intent ledger ids must be unique", exc=SchemaError)
    if ledger["read"] != manifest["read"]:
        raise IntegrityError("Intent ledger read digest differs from bundle read", code="ERR_PACKAGE_INTEGRITY")
    must_gaps = [i["id"] for i in ledger["intents"] if i["fate"] == "gap" and i["priority"] == "must"]
    if must_gaps:
        raise GateFailureError(f"must-priority intents declared as gaps: {must_gaps}", code="ERR_MUST_GAP", details={"intents": must_gaps})
    for intent in ledger["intents"]:
        need(0 <= intent["sample"] <= manifest["samples"], f"Intent {intent['id']} sample outside [0, S]", exc=SchemaError)
        need(0 <= intent["frame"] < manifest["frames"], f"Intent {intent['id']} frame outside [0, F)", exc=SchemaError)
        if intent["asset_path"] is not None:
            need(intent["asset_path"] in listed, f"Intent {intent['id']} asset_path not in bundle", exc=SchemaError)

    lock_entry = _role_files(manifest, "studio_lock")[0]
    need(manifest["studio_lock"] == f"sha256:{lock_entry['sha256']}", "studio_lock ref != studio_lock file digest", exc=IntegrityError)
    studio_lock = wire.validate(wire.STUDIO_LOCK_SCHEMA, docs[lock_entry["path"]])
    if studio_lock["protocol"] != lock_sha:
        raise IntegrityError("Studio Lock protocol digest drifted", code="ERR_PROTOCOL_DRIFT")
    view_entry = _role_files(manifest, "show_view")[0]
    need(manifest["show_view"] == f"sha256:{view_entry['sha256']}", "show_view ref != show_view file digest", exc=IntegrityError)
    for entry in _role_files(manifest, "anchor_pack"):
        wire.validate(wire.ANCHOR_PACK_SCHEMA, docs[entry["path"]])
    for entry in _role_files(manifest, "ref_a_profile"):
        wire.validate(wire.REF_A_PROFILE_SCHEMA, docs[entry["path"]])

    if verify_studio_lock:
        from production_engine.runtime.sequence_runner import compute_blender_digest, compute_engine_subtree_sha256

        engine_sha = (engine_subtree_fn or compute_engine_subtree_sha256)()
        if studio_lock["engine_subtree_sha256"] != engine_sha:
            raise IntegrityError(
                "Studio engine subtree drifted from bundle Studio Lock",
                code="ERR_STUDIO_DRIFT",
                details={"lock": studio_lock["engine_subtree_sha256"], "studio": engine_sha},
            )
        try:
            blender_digest = (blender_digest_fn or (lambda: compute_blender_digest()[0]))()
        except (OSError, ValueError, RuntimeError) as exc:
            raise IntegrityError(f"Blender digest unavailable: {exc}", code="ERR_BLENDER_DRIFT") from exc
        if studio_lock["blender_digest"] != blender_digest:
            raise IntegrityError(
                "Blender build drifted from bundle Studio Lock",
                code="ERR_BLENDER_DRIFT",
                details={"lock": studio_lock["blender_digest"], "studio": blender_digest},
            )

    takes: dict[str, dict[str, Any]] = {}
    for entry in _role_files(manifest, "take_stem"):
        hdr = read_wav_header(safe_file(root, entry["path"]))
        if hdr["sample_rate"] != wire.SAMPLE_RATE:
            raise SchemaError(
                f"take_stem {entry['path']} is {hdr['sample_rate']} Hz (48,000 Hz required; never resampled)",
                code="ERR_TAKE_RATE",
            )
        takes[entry["path"]] = {"sha256": entry["sha256"], **hdr}

    return {
        "schema": wire.BUNDLE_SCHEMA,
        "bundle_dir": str(root),
        "bundle_ref": package_store.package_ref(complete),
        "manifest": manifest,
        "manifest_sha256": pkg_sha[BUNDLE_MANIFEST],
        "protocol": lock_sha,
        "purpose": manifest["purpose"],
        "fps": [num, den],
        "frames": manifest["frames"],
        "samples": manifest["samples"],
        "frame_offset": studio_lock["frame_offset"],
        "intent_ledger": ledger,
        "studio_lock": studio_lock,
        "takes": takes,
        "files": {rel: {"role": e["role"], "kind": e["kind"], "sha256": e["sha256"]} for rel, e in listed.items()},
    }


def detect_handoff_schema(bundle_dir: Path | str) -> str:
    """Return the handoff schema id of ``bundle_dir`` (legacy ``handoff_manifest.json`` or wire ``manifest.json``)."""
    root = Path(bundle_dir).resolve()
    need(root.is_dir(), f"Handoff bundle directory not found: {root}", exc=PathSafetyError)
    has_wire = (root / BUNDLE_MANIFEST).is_file()
    has_legacy = (root / LEGACY_MANIFEST).is_file()
    need(not (has_wire and has_legacy), "Ambiguous handoff: both manifest.json and handoff_manifest.json present", exc=SchemaError)
    if has_legacy:
        return HANDOFF_SCHEMA
    need(has_wire, "Handoff bundle has neither manifest.json nor handoff_manifest.json", exc=SchemaError)
    doc = read_json_strict(safe_file(root, BUNDLE_MANIFEST))
    schema = doc.get("schema") if isinstance(doc, dict) else None
    need(schema == wire.BUNDLE_SCHEMA, f"Unsupported bundle schema: {schema!r}", exc=SchemaError)
    return wire.BUNDLE_SCHEMA


def intake(
    bundle_dir: Path | str,
    project_dir: Path | str | None = None,
    *,
    mode: str = "series",
    cache_root: Path | str | None = None,
    **acceptor_kwargs: Any,
) -> dict[str, Any]:
    """Dispatch on handoff schema: legacy staging (stops at ``G1``) or wire bundle -> L9 acceptor."""
    schema = detect_handoff_schema(bundle_dir)
    if schema == HANDOFF_SCHEMA:
        need(project_dir is not None, "Legacy studio-handoff/v1 intake requires project_dir", exc=SchemaError)
        return {"schema": schema, **stage_handoff_bundle(bundle_dir, project_dir, mode=mode, cache_root=cache_root)}
    validated = validate_wire_bundle(bundle_dir, **{k: acceptor_kwargs.pop(k) for k in ("verify_studio_lock", "engine_subtree_fn", "blender_digest_fn") if k in acceptor_kwargs})
    if not _BUNDLE_ACCEPTOR:
        return {"schema": schema, "accepted": False, "reason": "no bundle acceptor registered", "validated": validated}
    return {"schema": schema, "accepted": True, **_BUNDLE_ACCEPTOR[0](validated, project_dir=project_dir, **acceptor_kwargs)}
