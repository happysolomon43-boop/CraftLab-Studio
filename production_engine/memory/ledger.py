"""Content-addressed blobs and a hash-linked ``studio-event/v1`` DAG.

Two stream kinds share one store. A **set** stream (``evidence``, ``picks``) only grows, so two
machines merge by union. A **register** stream (``champion/…``, ``trial/…``) holds one current
value: concurrent writes leave two heads, which raise ``ERR_FORK`` until an event naming both
resolves them. An event's id is the digest of its body, so an edited event no longer loads.

Render workers never write here. Memory moves between machines as wave packs (``.tar.zst``,
or ``.tar.xz`` on a Python without zstd).
"""
from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path
from typing import Any, Mapping

from studio_core import wire
from studio_core.io import (
    IntegrityError,
    SchemaError,
    canonical_json_bytes,
    canonical_sha256,
    parse_json_strict,
    read_json_strict,
    sha256_file,
    write_json_atomic,
)

EVENT_SCHEMA = "studio-event/v1"
SET_STREAMS = ("evidence", "picks")
REGISTER_PREFIXES = ("champion", "trial")
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_PACK_MEMBERS = 100_000
NOTE_LIMIT = 2000


class ForkError(IntegrityError):
    default_code = "ERR_FORK"


class LedgerError(IntegrityError):
    default_code = "ERR_LEDGER"


def stream_kind(stream: str) -> str:
    if stream in SET_STREAMS:
        return "set"
    parts = stream.split("/")
    if len(parts) == 4 and parts[0] in REGISTER_PREFIXES and all(p and p not in (".", "..") for p in parts):
        return "register"
    raise SchemaError(f"unknown stream {stream!r}: evidence, picks, champion|trial/<medium>/<show>/<dept>")


class Ledger:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.events_dir = self.root / "events"
        self.blobs_dir = self.root / "blobs"

    # ---- blobs ---------------------------------------------------------------------------------
    def put_blob(self, data: bytes) -> str:
        digest = _sha(data)
        path = self.blobs_dir / digest
        if not path.is_file():
            _write_new(path, data)
        return digest

    def blob(self, digest: str) -> bytes:
        path = self.blobs_dir / _hex(digest)
        if not path.is_file() or sha256_file(path) != digest:
            raise LedgerError(f"blob {digest[:12]} is missing or altered")
        return path.read_bytes()

    # ---- events --------------------------------------------------------------------------------
    def events(self, stream: str | None = None) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        if not self.events_dir.is_dir():
            return out
        for path in sorted(self.events_dir.glob("*.json")):
            event = _checked(read_json_strict(path), path.stem)
            if stream is None or event["stream"] == stream:
                out[path.stem] = event
        return out

    def heads(self, stream: str) -> list[str]:
        events = self.events(stream)
        parents = {p for e in events.values() for p in e["parents"]}
        missing = parents - set(events)
        if missing:
            raise LedgerError(f"{stream}: {len(missing)} parent event(s) are missing")
        return sorted(set(events) - parents)

    def current(self, stream: str) -> tuple[str, dict[str, Any]] | None:
        """The single head of a register stream, or None; two heads are a fork."""
        if stream_kind(stream) != "register":
            raise SchemaError(f"{stream} is a set stream; read its events()")
        heads = self.heads(stream)
        if len(heads) > 1:
            raise ForkError(f"{stream} has {len(heads)} concurrent heads", details={"stream": stream, "heads": heads})
        return (heads[0], self.events(stream)[heads[0]]) if heads else None

    def append(self, stream: str, payload: Mapping[str, Any], *, actor: str,
               parents: list[str] | None = None) -> str:
        """Add an event. A register write must name exactly the heads it replaces.

        Set events carry no parents, so the same fact recorded twice is one event.
        """
        kind = stream_kind(stream)
        if not actor:
            raise SchemaError("an event needs an actor")
        if kind == "set":
            chosen: list[str] = []
        else:
            heads = self.heads(stream)
            chosen = sorted(heads if parents is None else parents)
            if parents is None and len(heads) > 1:
                raise ForkError(f"{stream} is forked; name both heads to resolve it", details={"heads": heads})
            if chosen != heads:
                raise ForkError(f"{stream} moved since it was read", details={"expected": chosen, "heads": heads})
        body = {"schema": EVENT_SCHEMA, "stream": stream, "kind": kind, "parents": chosen,
                "actor": actor, "payload": dict(payload)}
        ident = canonical_sha256(body)
        path = self.events_dir / f"{ident}.json"
        if not path.is_file():
            write_json_atomic(path, body, sort_keys=True)
        return ident

    # ---- wave packs ----------------------------------------------------------------------------
    def export_pack(self, out_dir: Path | str) -> Path:
        """Everything in the ledger, as one archive named by its content."""
        members = [(f"events/{p.name}", p) for p in sorted(self.events_dir.glob("*.json"))] \
            + [(f"blobs/{p.name}", p) for p in sorted(self.blobs_dir.glob("*")) if p.is_file()]
        digest = canonical_sha256([name for name, _ in members])
        suffix, mode = _pack_format()
        out = Path(out_dir) / f"wave_{digest[:16]}{suffix}"
        out.parent.mkdir(parents=True, exist_ok=True)
        partial = out.with_name(out.name + ".part")
        with tarfile.open(partial, mode) as tar:
            for name, path in members:
                data = path.read_bytes()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        partial.replace(out)
        return out

    def import_pack(self, pack: Path | str) -> dict[str, int]:
        """Union a wave pack in. Every member is verified before any is written."""
        verified: list[tuple[Path, bytes]] = []
        with tarfile.open(pack, "r:*") as tar:
            for count, member in enumerate(tar):
                folder, _, name = member.name.partition("/")
                if count >= MAX_PACK_MEMBERS or not member.isfile() or member.size > MAX_MEMBER_BYTES \
                        or folder not in ("events", "blobs"):
                    raise LedgerError(f"wave pack member refused: {member.name!r}")
                data = tar.extractfile(member).read()
                if folder == "events":
                    if not name.endswith(".json"):
                        raise LedgerError(f"wave pack member refused: {member.name!r}")
                    ident = _hex(name[:-5])
                    _checked(parse_json_strict(data, label=member.name), ident)
                    verified.append((self.events_dir / name, data))
                else:
                    if _sha(data) != _hex(name):
                        raise LedgerError(f"blob in the wave pack does not match its name: {name[:12]}")
                    verified.append((self.blobs_dir / name, data))
        added = {"events": 0, "blobs": 0}
        for path, data in verified:
            if not path.is_file():
                _write_new(path, data)
                added[path.parent.name] += 1
        return added

    # ---- ingest --------------------------------------------------------------------------------
    def ingest_evidence(self, path: Path | str, *, actor: str = "ingest") -> int:
        """``studio/evidence.jsonl`` of a finished run, one set event per file."""
        rows = []
        for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                row = parse_json_strict(line, label=f"evidence line {number}")
                if not isinstance(row, dict) or not {"intent", "kind", "status"} <= set(row):
                    raise SchemaError(f"evidence line {number}: needs intent, kind and status")
                rows.append(row)
        source = sha256_file(path)
        self.append("evidence", {"type": "run_evidence", "source_sha256": source, "rows": rows}, actor=actor)
        return len(rows)

    def ingest_feedback(self, path: Path | str, *, actor: str = "ingest") -> int:
        """Scrubbed studio feedback. Notes are stored as untrusted data and are never executed."""
        doc = wire.validate(wire.FEEDBACK_SCHEMA, read_json_strict(path, max_bytes=1024 * 1024))
        for item in doc["items"]:
            note = "".join(c for c in item["note_untrusted"] if c.isprintable() or c == " ")[:NOTE_LIMIT]
            self.append("evidence", {"type": "feedback", "show": doc["show"], "episode": doc["episode"],
                                     **item, "note_untrusted": note}, actor=actor)
        return len(doc["items"])

    def status(self) -> dict[str, Any]:
        events = self.events()
        streams: dict[str, int] = {}
        for event in events.values():
            streams[event["stream"]] = streams.get(event["stream"], 0) + 1
        forks = sorted(s for s in streams if stream_kind(s) == "register" and len(self.heads(s)) > 1)
        return {"root": str(self.root), "events": len(events), "streams": dict(sorted(streams.items())),
                "forks": forks}


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _hex(value: str) -> str:
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise LedgerError(f"not a sha256 name: {value[:24]!r}")
    return value


def _checked(body: Any, ident: str) -> dict[str, Any]:
    if not isinstance(body, dict) or set(body) != {"schema", "stream", "kind", "parents", "actor", "payload"} \
            or body["schema"] != EVENT_SCHEMA or canonical_sha256(body) != ident:
        raise LedgerError(f"event {ident[:12]} is altered or not a {EVENT_SCHEMA}")
    if stream_kind(body["stream"]) != body["kind"]:
        raise LedgerError(f"event {ident[:12]}: kind does not match its stream")
    return body


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(data)
    partial.replace(path)


def _pack_format() -> tuple[str, str]:
    try:
        import compression.zstd  # noqa: F401  (Python 3.14+)

        return ".tar.zst", "w:zst"
    except ImportError:
        return ".tar.xz", "w:xz"
