"""Vendor-agnostic ``studio-handoff/v1`` bundle validation & immutable staging (stops at G1 Scope Lock).

Strictly zero imports from any external companion repo (e.g. ``craftlab``).
Treats all bundle content as untrusted data, enforces ``safe_file`` path boundaries,
verifies every SHA-256 digest, blocks identity/voice-cloning leaks and ``craftlab``
imports, and stages anchor media strictly under gitignored ``assets/cache/``.
"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path
from typing import Any

from director_engine.creative.series_bible import SeriesBible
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

HANDOFF_SCHEMA = "studio-handoff/v1"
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


def _check_no_craftlab_imports(path: Path) -> None:
    if path.suffix.lower() != ".py":
        return
    src = path.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(src, str(path))
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0].lower() == "craftlab":
                    raise GateFailureError(
                        f"Handoff bundle contains forbidden craftlab import in {path.name}",
                        code="ERR_FORBIDDEN_TRANSFER",
                    )
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if (node.module or "").split(".")[0].lower() == "craftlab":
                raise GateFailureError(
                    f"Handoff bundle contains forbidden craftlab import in {path.name}",
                    code="ERR_FORBIDDEN_TRANSFER",
                )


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
    manifest_path = safe_file(root, "handoff_manifest.json")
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
        _check_no_craftlab_imports(fp)
        actual_sha = sha256_file(fp)
        if actual_sha != exp_sha:
            raise IntegrityError(
                f"Handoff file SHA-256 mismatch for {rel!r}",
                details={"role": role, "path": rel, "expected": exp_sha, "actual": actual_sha},
            )
        if fp.suffix.lower() == ".json":
            _check_identity_firewall(read_json_strict(fp), rel)
        verified_files[str(role)] = {"role": str(role), "path": rel, "sha256": actual_sha, "abs_path": fp}

    # Block any stray .py files attempting to sneak craftlab imports inside the bundle
    for child in sorted(root.rglob("*.py")):
        _check_no_craftlab_imports(child)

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
