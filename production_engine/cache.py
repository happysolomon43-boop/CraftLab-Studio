"""Conservative, content-addressed shot checkpoints with stat-keyed warm cache (<50 ms)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from studio_core.io import PathSafetyError, read_json_strict, sha256_file, studio_root, write_json_atomic

ROOT = studio_root()
B = ROOT / "bounce"
_DIGEST_CACHE: dict[tuple[str, int, int], str] = {}


def _cached_digest_stat(path_str: str, st: os.stat_result) -> str:
    key = (path_str, st.st_mtime_ns, st.st_size)
    cached = _DIGEST_CACHE.get(key)
    if cached is not None:
        return cached
    digest = sha256_file(path_str)
    _DIGEST_CACHE[key] = digest
    return digest


def _rel_name(path_str: str, root_str: str) -> str:
    if path_str.startswith(root_str):
        return path_str[len(root_str):].replace(os.sep, "/")
    return path_str


def fingerprint(paths: Any, root: Path | str = ROOT, *, strict_missing: bool = False) -> str:
    """Compute SHA-256 fingerprint over paths, explicitly recording missing paths."""
    import stat as _stat

    root_str = str(root).rstrip(os.sep) + os.sep
    h = hashlib.sha256()
    unique = sorted({str(p) for p in paths})
    for path_str in unique:
        name = _rel_name(path_str, root_str)
        try:
            st = os.stat(path_str)
        except OSError:
            st = None
        if st is not None and _stat.S_ISREG(st.st_mode):
            digest = _cached_digest_stat(path_str, st)
            line = f'{{"path":{json.dumps(name, ensure_ascii=False)},"sha256":"{digest}"}}\n'
        else:
            if strict_missing:
                raise PathSafetyError(f"Missing fingerprinted input: {name}")
            line = f'{{"missing":true,"path":{json.dumps(name, ensure_ascii=False)}}}\n'
        h.update(line.encode("utf-8"))
    return h.hexdigest()


def _set_inputs(name: str) -> tuple[list[Path], set[str]]:
    """Files that decide a set's render and the asset ids it places."""
    from . import world_library

    world = world_library.resolve_world(name, root=ROOT)
    if world is not None:
        return sorted(world.paths.values()), {m["asset_id"] for m in world.manifest.get("mounts", [])}
    library = world_library.legacy_library()
    files, placed = library.set_dependencies(name) if library is not None else ([], set())
    return files, placed | {name}  # a native set collection is pinned by its own asset folder


def managed_inputs(plan: dict[str, Any]) -> list[Path]:
    """Return pinned registry blobs & local asset files directly referenced by ``plan``."""
    from .asset_registry import AssetRegistry

    reg = AssetRegistry(ROOT)
    idx = reg.load_index()
    out: list[Path] = []
    names: set[str] = set()
    for beat in plan.get("beats", []):
        for p in beat.get("props", []):
            prop_id = p.get("prop")
            if isinstance(prop_id, str) and prop_id:
                names.add(prop_id)
        for p in beat.get("physics", {}).get("assets", []):
            asset_id = p.get("asset")
            if isinstance(asset_id, str) and asset_id:
                names.add(asset_id)
        for r in beat.get("articulated", {}).values():
            if isinstance(r, dict) and "asset" in r and "starter" not in r:
                names.add(str(r["asset"]))
        base = str(beat.get("set", ""))
        if base.endswith("_night") and base != "baseplate_night":
            base = base[:-6]
        if base:
            files, placed = _set_inputs(base)
            out.extend(files)
            names.update(placed)

    for name in sorted(names):
        target_id = idx["aliases"].get(name, name)
        if target_id in idx["assets"]:
            entry = idx["assets"][target_id]
            rev = entry["revisions"][entry["latest_revision"]]
            for meta in rev["files"].values():
                blob = reg.blob_path(meta["sha256"])
                out.append(blob)
        else:
            # Direct fallback to declared managed folder (no broad rglob of assets/)
            cand_dir = ROOT / "assets" / "premium_library" / name
            if cand_dir.is_dir():
                out.extend(sorted(p for p in cand_dir.iterdir() if p.is_file()))
    return out


_SHARED_INPUTS_CACHE: list[Path] | None = None


def _adapter_enabled() -> bool:
    from . import world_library

    return world_library.legacy_library() is not None


def _core_code_files() -> list[Path]:
    global _SHARED_INPUTS_CACHE
    adapter_on = _adapter_enabled()
    if _SHARED_INPUTS_CACHE is not None and _SHARED_INPUTS_CACHE[0] == adapter_on:
        return _SHARED_INPUTS_CACHE[1]
    files: list[Path] = []
    scan_dirs: list[Path] = [
        ROOT / "studio_core",
        ROOT / "blender",
        ROOT / "audio_tools",
        ROOT / "reference_engine",
        ROOT / "cinematic_engine",
        ROOT / "character_engine",
        ROOT / "motion_engine",
        ROOT / "physics_engine",
        ROOT / "production_engine",
        ROOT / "visual_asset_engine",
        ROOT / "director_engine",
        ROOT / "rigging_engine",
        ROOT / "world_engine",
        ROOT / "fabrication_engine",
        ROOT / "look_engine",
        ROOT / "vfx_engine",
    ]
    if adapter_on:
        scan_dirs.extend([
            B / "core",
            B / "camera",
            B / "render",
            B / "tools",
            ROOT / "roblox_adapter",
        ])
    suffixes = {".py", ".json", ".md", ".blend", ".png", ".jpg", ".obj", ".mesh", ".wav", ".ttf"}
    for directory in scan_dirs:
        if not directory.is_dir():
            continue
        for f in directory.rglob("*"):
            if "__pycache__" in f.parts:
                continue
            if f.suffix in suffixes and f.is_file():
                files.append(f)
    for rel_file in ("blender_runtime.py", "settings.py", "settings.json", "production_studio.py", "studio_tools.py"):
        p = ROOT / rel_file
        if p.is_file():
            files.append(p)
    result = sorted(set(files))
    _SHARED_INPUTS_CACHE = (adapter_on, result)
    return result


def shared_inputs(plan: dict[str, Any] | None = None) -> list[Path]:
    """Return scoped code & declared asset inputs without broad assets/ or vendor/ walks."""
    files = list(_core_code_files())
    if plan is not None:
        files.extend(managed_inputs(plan))
    return files


def clear_caches() -> None:
    """Clear in-process stat/file caches (useful for tests after adding/removing files)."""
    global _SHARED_INPUTS_CACHE
    _DIGEST_CACHE.clear()
    _SHARED_INPUTS_CACHE = None


def shared_signature(plan: dict[str, Any] | None = None) -> str:
    return fingerprint(shared_inputs(plan))


def shot_key(shared: str, bake: Path | str, quality: str, res: str, samples: int, renderer: Any) -> str:
    return hashlib.sha256(
        json.dumps([shared, sha256_file(bake), quality, res, samples, renderer], separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def renderer_identity(exe: Path | str) -> list[Any]:
    p = Path(exe)
    if not p.is_file():
        raise ValueError("Resume requires a real configured Blender executable")
    from blender_runtime import executable_identity

    return [
        str(p.resolve()),
        sha256_file(p),
        executable_identity(p),
        {
            k: os.environ.get(k)
            for k in (
                "CUDA_VISIBLE_DEVICES",
                "HIP_VISIBLE_DEVICES",
                "ONEAPI_DEVICE_SELECTOR",
                "BLENDER_USER_CONFIG",
                "BLENDER_USER_SCRIPTS",
            )
        },
    ]


def _frames(directory: Path, count: int) -> list[Path]:
    frames = list((Path(directory) / "frames").glob("*.png"))
    if any(not f.stem.isdigit() for f in frames):
        raise ValueError("Invalid frame filename")
    frames.sort(key=lambda f: int(f.stem))
    if [int(f.stem) for f in frames] != list(range(1, count + 1)):
        raise ValueError("Incomplete frame checkpoint")
    return frames


def seal(directory: Path | str, key: str, count: int) -> None:
    d = Path(directory)
    frames = _frames(d, count)
    write_json_atomic(
        d / "checkpoint.json",
        {
            "schema": 1,
            "key": key,
            "count": count,
            "report": sha256_file(d / "cinematic_render_report.json"),
            "frames": {f.name: sha256_file(f) for f in frames},
        },
    )


def reusable(directory: Path | str, key: str, count: int) -> bool:
    d = Path(directory)
    try:
        m = read_json_strict(d / "checkpoint.json")
        frames = _frames(d, count)
        return (
            m["schema"] == 1
            and m["key"] == key
            and m["count"] == count
            and m["report"] == sha256_file(d / "cinematic_render_report.json")
            and m["frames"] == {f.name: sha256_file(f) for f in frames}
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def cinematic_inputs(cfg: dict[str, Any], resolver: Any = None) -> list[Path]:
    def _res(val: str | Path) -> Path:
        if resolver is not None:
            return Path(resolver(val))
        p = Path(val)
        return p if p.is_absolute() else (studio_root() / p)

    paths: list[Path] = []
    if cfg["lighting"]["hdri"]:
        paths.append(_res(cfg["lighting"]["hdri"]))
    for rule in cfg["materials"]["rules"]:
        for key in ("normal", "roughness_map"):
            if key in rule:
                paths.append(_res(rule[key]))
    return paths
