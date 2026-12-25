"""Layer-2 read-only asset discovery across AssetRegistry and installed library manifests.

Zero upward imports from reference_engine, director_engine, or higher domain layers.
Optional runtime plugins (e.g. roblox_adapter in P02) attach via ``register_provider()``.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Callable

from studio_core.io import read_json_strict, sha256_file, studio_root

from .asset_registry import AssetRegistry

ProviderFn = Callable[[Path], list[dict[str, Any]]]
_PROVIDERS: list[ProviderFn] = []


def register_provider(fn: ProviderFn) -> None:
    """Register an optional adapter/domain inventory provider."""
    if fn not in _PROVIDERS:
        _PROVIDERS.append(fn)


def clear_providers() -> None:
    _PROVIDERS.clear()


def _parse_static_dict(py_path: Path, var_name: str) -> dict[str, Any]:
    """Safely read top-level literal dict assignments (e.g. SETS/PROPS) without importing."""
    if not py_path.is_file():
        return {}
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == var_name:
                        val = ast.literal_eval(node.value)
                        if isinstance(val, dict):
                            return val
    except (OSError, SyntaxError, ValueError):
        return {}
    return {}


def _read_registry_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    reg = AssetRegistry(root)
    for entry in reg.list_assets():
        rev = entry["revisions"][entry["latest_revision"]]
        rows.append(
            {
                "kind": "registry_asset",
                "id": entry["asset_id"],
                "tags": entry.get("tags", []),
                "license": entry.get("source_license"),
                "epistemic_tag": entry.get("epistemic_tag"),
                "revision_descriptor": {
                    "kind": "registry_asset",
                    "id": entry["asset_id"],
                    "revision": rev["primary_sha256"],
                    "capabilities": list(entry.get("tags", [])),
                },
            }
        )
    return rows


def _read_avatar_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    base = root / "assets" / "avatars_classic"
    if not base.is_dir():
        return rows
    for p in sorted(base.iterdir()):
        avatar_json = p / "avatar.json"
        if not avatar_json.is_file():
            continue
        try:
            doc = read_json_strict(avatar_json)
            row: dict[str, Any] = {
                "kind": "character",
                "id": p.name,
                "managed": bool(doc.get("schema") in (1, 2) or doc.get("identity")),
            }
            if doc.get("identity"):
                row["identity"] = doc["identity"]
            if "version" in doc:
                row["version"] = doc["version"]
            if "description" in doc:
                row["description"] = doc["description"]
            info = doc.get("atelier")
            if isinstance(info, dict):
                portrait = info.get("portrait")
                portrait_faces: list[str] = []
                portrait_caps: dict[str, Any] = {}
                if isinstance(portrait, dict) and portrait.get("schema") == "portrait-composition/v2":
                    artwork = portrait.get("artwork") or {}
                    portrait_faces = list(artwork)
                    portrait_caps = {k: v.get("capabilities", {}) for k, v in artwork.items() if isinstance(v, dict)}
                row["atelier"] = {
                    "foundation": info.get("foundation"),
                    "needs": info.get("needs", []),
                    "portrait": bool(portrait),
                    "portrait_faces": portrait_faces,
                    "portrait_capabilities": portrait_caps,
                    "private_only": bool(info.get("private_only", False)),
                }
            rows.append(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({"kind": "invalid_asset", "id": p.name, "error": str(exc)})
    return rows


def _read_prop_and_set_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    # Read legacy set/prop metadata statically without importing bounce or reference_engine.
    props = _parse_static_dict(root / "bounce" / "core" / "propinfo.py", "PROPS")
    for name, meta in props.items():
        rows.append({"kind": "prop", "id": name, "metadata": meta})

    sets = _parse_static_dict(root / "bounce" / "render" / "setinfo.py", "SETS")
    setlib = root / "bounce" / "render" / "setlib"
    seen_sets: set[str] = set()
    for name, meta in sets.items():
        seen_sets.add(name)
        desc = str(meta.get("use", "")) if isinstance(meta, dict) else ""
        row: dict[str, Any] = {"kind": "set", "id": name, "description": desc}
        meta_file = setlib / f"{name}.json"
        if meta_file.is_file():
            try:
                doc = read_json_strict(meta_file)
                if "architecture" in doc:
                    row["description"] = (row["description"] + " · authored architecture").strip(" ·")
                row["revision_descriptor"] = {
                    "kind": "set",
                    "id": name,
                    "revision": sha256_file(meta_file),
                }
            except (OSError, ValueError):
                pass
        rows.append(row)
    if setlib.is_dir():
        for meta_file in sorted(setlib.glob("*.json")):
            sid = meta_file.stem
            if sid in seen_sets:
                continue
            try:
                doc = read_json_strict(meta_file)
                desc = str(doc.get("description") or doc.get("use") or "")
                rows.append(
                    {
                        "kind": "set",
                        "id": sid,
                        "description": desc,
                        "revision_descriptor": {
                            "kind": "set",
                            "id": sid,
                            "revision": sha256_file(meta_file),
                        },
                    }
                )
            except (OSError, ValueError) as exc:
                rows.append({"kind": "invalid_asset", "id": sid, "error": str(exc)})
    return rows


def _read_premium_and_media_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    prop_lib = root / "assets" / "premium_library"
    if prop_lib.is_dir():
        for p in sorted(prop_lib.iterdir()):
            manifest_path = p / "manifest.json"
            if not p.is_dir() or p.name.startswith(".") or not manifest_path.is_file():
                continue
            try:
                m = read_json_strict(manifest_path)
                if m.get("schema") == 3 and m.get("native_kind") == "set":
                    continue
                row: dict[str, Any] = {
                    "kind": "prop",
                    "id": p.name,
                    "metadata": m,
                    "description": f"{m.get('category', 'prop')} (managed geometry)",
                    "revision_descriptor": {
                        "kind": "prop",
                        "id": p.name,
                        "revision": sha256_file(manifest_path),
                    },
                }
                rows.append(row)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                rows.append({"kind": "invalid_asset", "id": p.name, "error": str(exc)})

    portrait_catalog = root / "assets" / "private_starter" / "portrait_catalog.json"
    if portrait_catalog.is_file():
        try:
            doc = read_json_strict(portrait_catalog)
            entries = doc.get("faces", doc.get("portraits", [])) if isinstance(doc, dict) else doc
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        rows.append({"kind": "portrait_face", **entry})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({"kind": "invalid_asset", "id": "portrait_collection", "error": str(exc)})

    return rows


def catalog(query: str = "", *, root: Path | str | None = None) -> list[dict[str, Any]]:
    """Discover registered and installed assets without mutating sources or importing upward."""
    base = Path(root).resolve() if root is not None else studio_root()
    rows: list[dict[str, Any]] = []
    rows.extend(_read_registry_rows(base))
    rows.extend(_read_avatar_rows(base))
    rows.extend(_read_prop_and_set_rows(base))
    rows.extend(_read_premium_and_media_rows(base))
    for provider in list(_PROVIDERS):
        rows.extend(provider(base))
    q = query.casefold()
    return [r for r in rows if q in str(r).casefold()]
