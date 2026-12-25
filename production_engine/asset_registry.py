"""Content-addressed asset registry (assets/registry/) with immutable SHA-256 blobs."""

from __future__ import annotations

import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio_core.io import (
    IntegrityError,
    PathSafetyError,
    SchemaError,
    copy_chunked,
    read_json_strict,
    safe_file,
    sha256_file,
    studio_root,
    write_json_atomic,
)
from studio_core.types import AssetRevision, EpistemicTag, ident, migrate_epistemic_tag, need, nonempty_text

INDEX_SCHEMA = "asset-registry-index/v1"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _guess_media_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    if guessed:
        return guessed
    ext = path.suffix.lower()
    return {
        ".glb": "model/gltf-binary",
        ".gltf": "model/gltf+json",
        ".blend": "application/x-blender",
        ".obj": "model/obj",
        ".json": "application/json",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".wav": "audio/wav",
        ".vdb": "application/octet-stream",
        ".abc": "application/octet-stream",
    }.get(ext, "application/octet-stream")


class AssetRegistry:
    """Immutable CAS blob store and atomic manifest index under ``assets/registry/``."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.studio_root = Path(root).resolve() if root is not None else studio_root()
        self.base = self.studio_root / "assets" / "registry"
        self.objects_dir = self.base / "objects" / "sha256"
        self.index_path = self.base / "index.json"

    def _empty_index(self) -> dict[str, Any]:
        return {"schema": INDEX_SCHEMA, "assets": {}, "aliases": {}}

    def load_index(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return self._empty_index()
        doc = read_json_strict(self.index_path)
        need(
            isinstance(doc, dict)
            and doc.get("schema") == INDEX_SCHEMA
            and isinstance(doc.get("assets"), dict)
            and isinstance(doc.get("aliases"), dict),
            "Corrupt asset registry index",
            exc=IntegrityError,
        )
        return doc

    def _save_index(self, doc: dict[str, Any]) -> str:
        return write_json_atomic(self.index_path, doc, sort_keys=True)

    def blob_path(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise SchemaError(f"Invalid SHA-256 digest: {sha256!r}")
        return self.objects_dir / sha256[:2] / sha256

    def register_blob(
        self,
        src_path: Path | str,
        *,
        media_type: str | None = None,
        producer_id: str = "asset_registry@1.0.0",
    ) -> AssetRevision:
        """Store file immutably in CAS (0o444) and return its AssetRevision."""
        src = Path(src_path)
        need(src.is_file() and not src.is_symlink(), f"Blob source missing or symlink: {src}", exc=PathSafetyError)
        digest = sha256_file(src)
        dest = self.blob_path(digest)
        if dest.exists():
            actual = sha256_file(dest)
            need(actual == digest, f"Corrupt CAS blob detected: {digest}", exc=IntegrityError)
            size = dest.stat().st_size
        else:
            copied_sha, size = copy_chunked(src, dest)
            need(copied_sha == digest, "Source changed while ingesting CAS blob", exc=IntegrityError)
            try:
                os.chmod(dest, 0o444)
            except OSError:
                pass
        return AssetRevision(
            sha256=digest,
            size_bytes=size,
            media_type=media_type or _guess_media_type(src),
            producer_id=producer_id,
        )

    def register_asset(
        self,
        asset_id: str,
        files_map: dict[str, Path | str],
        *,
        source_license: str = "unspecified",
        provenance: dict[str, Any] | None = None,
        tags: tuple[str, ...] | list[str] = (),
        epistemic_tag: EpistemicTag | str = EpistemicTag.STATED,
        revision_id: str | None = None,
        alias: str | None = None,
        producer_id: str = "asset_registry@1.0.0",
    ) -> dict[str, Any]:
        """Register a versioned asset whose files live immutably in CAS."""
        ident(asset_id, label="asset_id")
        need(bool(files_map), "Asset must include at least one file")
        nonempty_text(source_license, "source_license", limit=512)
        tag_enum = (
            epistemic_tag
            if isinstance(epistemic_tag, EpistemicTag)
            else migrate_epistemic_tag(epistemic_tag)
        )
        file_revs: dict[str, dict[str, Any]] = {}
        primary_sha = ""
        for rel_name in sorted(files_map):
            need(
                bool(rel_name)
                and not rel_name.startswith("/")
                and ".." not in rel_name.split("/")
                and "\\" not in rel_name,
                f"Invalid relative asset member: {rel_name!r}",
                exc=PathSafetyError,
            )
            rev = self.register_blob(files_map[rel_name], producer_id=producer_id)
            file_revs[rel_name] = rev.to_dict()
            if rel_name == "manifest.json" or not primary_sha:
                primary_sha = rev.sha256

        rev_key = revision_id or primary_sha[:12]
        doc = self.load_index()
        entry = doc["assets"].setdefault(
            asset_id,
            {
                "asset_id": asset_id,
                "latest_revision": rev_key,
                "revisions": {},
                "aliases": [],
                "tags": [],
                "source_license": source_license,
                "epistemic_tag": tag_enum.value,
                "provenance": {},
            },
        )
        entry["revisions"][rev_key] = {
            "revision_id": rev_key,
            "registered_utc": _utc_now(),
            "primary_sha256": primary_sha,
            "files": file_revs,
        }
        entry["latest_revision"] = rev_key
        entry["source_license"] = source_license
        entry["epistemic_tag"] = tag_enum.value
        if provenance:
            entry["provenance"] = dict(provenance)
        merged_tags = sorted(set(entry.get("tags", [])) | {str(t) for t in tags})
        entry["tags"] = merged_tags
        if alias:
            if alias not in entry["aliases"]:
                entry["aliases"].append(alias)
            doc["aliases"][alias] = asset_id
        self._save_index(doc)
        return entry

    def get_asset(self, asset_id_or_alias: str, revision_id: str | None = None) -> dict[str, Any]:
        """Resolve asset by ID or alias and return metadata + selected revision."""
        doc = self.load_index()
        target_id = doc["aliases"].get(asset_id_or_alias, asset_id_or_alias)
        if target_id not in doc["assets"]:
            raise SchemaError(f"Asset not found in registry: {asset_id_or_alias!r}")
        entry = doc["assets"][target_id]
        rev_key = revision_id or entry["latest_revision"]
        if rev_key not in entry["revisions"]:
            raise SchemaError(f"Revision {rev_key!r} not found for asset {target_id!r}")
        return {
            **entry,
            "active_revision": entry["revisions"][rev_key],
        }

    def verify_asset(self, asset_id_or_alias: str, revision_id: str | None = None) -> bool:
        """Verify every CAS blob referenced by the asset matches its recorded SHA-256."""
        record = self.get_asset(asset_id_or_alias, revision_id)
        for rel_name, meta in record["active_revision"]["files"].items():
            rev = AssetRevision.from_dict(meta)
            blob = self.blob_path(rev.sha256)
            if not blob.is_file():
                raise IntegrityError(f"Missing CAS blob for {record['asset_id']}/{rel_name}: {rev.sha256}")
            if sha256_file(blob) != rev.sha256:
                raise IntegrityError(f"Corrupt CAS blob for {record['asset_id']}/{rel_name}: {rev.sha256}")
        return True

    def list_assets(self, query: str = "", tag: str | None = None) -> list[dict[str, Any]]:
        doc = self.load_index()
        q = query.casefold()
        out: list[dict[str, Any]] = []
        for asset_id in sorted(doc["assets"]):
            entry = doc["assets"][asset_id]
            if tag and tag not in entry.get("tags", []):
                continue
            if q and q not in str(entry).casefold():
                continue
            out.append(entry)
        return out

    def sync_premium_library(self, lib_dir: Path | str | None = None) -> dict[str, Any]:
        """Idempotently register every directory under assets/premium_library/ into CAS."""
        lib = Path(lib_dir) if lib_dir is not None else (self.studio_root / "assets" / "premium_library")
        registered: list[str] = []
        if not lib.is_dir():
            return {"registered": registered, "count": 0}
        for child in sorted(lib.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.is_symlink():
                continue
            manifest_path = child / "manifest.json"
            if not manifest_path.is_file():
                continue
            manifest = read_json_strict(manifest_path)
            files_map = {
                p.relative_to(child).as_posix(): p
                for p in sorted(child.rglob("*"))
                if p.is_file() and not p.is_symlink()
            }
            lic = str(manifest.get("license") or "unspecified")
            category = str(manifest.get("category") or "prop")
            provenance = {
                "origin": "assets/premium_library",
                "source": manifest.get("source", ""),
                "author": manifest.get("author", ""),
                "legacy_schema": manifest.get("schema"),
            }
            self.register_asset(
                child.name,
                files_map,
                source_license=lic,
                provenance=provenance,
                tags=("premium_library", category),
                epistemic_tag=EpistemicTag.STATED,
                alias=child.name,
                producer_id="sync_premium_library@1.0.0",
            )
            registered.append(child.name)
        return {"registered": registered, "count": len(registered)}
