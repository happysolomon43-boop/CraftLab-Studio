"""Vendored Lab <-> Studio wire schemas, ``protocol.lock`` verifier, and forbidden-transfer guards.

Layer-0 module: standard library + ``studio_core`` only. This is the **single** place in the
Studio tree that names the upstream companion repository: every other module imports the
schema-name constants and guards below instead of spelling them out (data crosses; code never
crosses).

Schema specs use a tiny closed declarative grammar so that the canonical JSON of every spec can be
hashed into ``protocol.lock``. Any edit to a spec changes its digest and raises
``ERR_PROTOCOL_DRIFT`` until the lock is deliberately regenerated (and mirrored upstream).

Spec grammar (all objects are closed — ``additionalProperties: false``)::

    "str" | "int" | "num" | "bool" | "any" | "sha256" | "ref"   # ref = "sha256:<64-hex>"
    {"enum": [...]}                     # literal choice
    {"nullable": <spec>}               # spec or null
    {"list": <spec>, "min": n?}        # homogeneous array
    {"tuple": [<spec>, ...]}           # fixed-length array
    {"object": {key: <spec>}, "optional": [keys]?}   # closed object
    {"map": <spec>}                    # open-keyed object with homogeneous values
    {"oneof": [<spec>, ...]}           # first matching spec wins
"""

from __future__ import annotations

import ast
import hashlib
import importlib.abc
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from studio_core.io import (
    IntegrityError,
    SchemaError,
    StudioError,
    canonical_json_bytes,
    canonical_sha256,
    parse_json_strict,
)

PROTOCOL_VERSION = "craftlab-wire/v4"
LOCK_PATH = Path(__file__).resolve().with_name("protocol.lock")

# ---------------------------------------------------------------------------
# Schema identifiers (the only spelling of the companion namespace in Studio)
# ---------------------------------------------------------------------------

BUNDLE_SCHEMA = "craftlab.bundle/v1"
INTENT_LEDGER_SCHEMA = "craftlab.intent-ledger/v1"
CAPABILITY_SCHEMA = "studio-capability/v1"
GO_SCHEMA = "craftlab.go/v1"
STOP_SCHEMA = "craftlab.stop/v1"
RECEIPT_SCHEMA = "craftlab.receipt/v1"
AV_PARITY_SCHEMA = "studio-av-parity/v1"
FEEDBACK_SCHEMA = "craftlab.studio-feedback/v1"
SHOW_MASTERS_SCHEMA = "studio-show-masters/v1"
REF_A_PROFILE_SCHEMA = "studio-ref-a-profile/v1"
ACTION_PORT_SCHEMA = "studio-action-port/v1"
ANCHOR_PACK_SCHEMA = "studio-anchor-pack/v2"
# Boundary artifacts that also cross the wire inside every bundle/package:
STUDIO_LOCK_SCHEMA = "craftlab.studio-lock/v1"
PACKAGE_COMPLETE_SCHEMA = "package-complete/v1"

FORBIDDEN_TRANSFER_ROOTS = frozenset({"craftlab"})
SAMPLE_RATE = 48_000
DEFAULT_FRAME_OFFSET = 240

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_REF = re.compile(r"^sha256:[0-9a-f]{64}$")

# ---------------------------------------------------------------------------
# Spec helpers (pure data; hashed into protocol.lock)
# ---------------------------------------------------------------------------


def _obj(fields: dict[str, Any], optional: Iterable[str] = ()) -> dict[str, Any]:
    spec: dict[str, Any] = {"object": fields}
    opt = sorted(optional)
    if opt:
        spec["optional"] = opt
    return spec


def _const(value: str) -> dict[str, Any]:
    return {"enum": [value]}


def _nullable(spec: Any) -> dict[str, Any]:
    return {"nullable": spec}


def _list(spec: Any, min_items: int = 0) -> dict[str, Any]:
    out: dict[str, Any] = {"list": spec}
    if min_items:
        out["min"] = min_items
    return out


_RATIONAL = {"tuple": ["int", "int"]}
_FEATURE_STATUS = {"enum": ["honored", "ignored", "rejected"]}
_BUNDLE_ROLES = [
    "take_stem",
    "stems_timing",
    "intent_ledger",
    "direction",
    "studio_lock",
    "show_view",
    "known_gaps",
    "contract",
    "baked_asset",
    "anchor_pack",
    "ref_a_profile",
    "informational",
]
_FINISH_DEPTS = ["lighting", "look_comp", "linework", "camera", "motion", "vfx", "audio"]

WIRE_SPECS: dict[str, dict[str, Any]] = {
    BUNDLE_SCHEMA: _obj(
        {
            "schema": _const(BUNDLE_SCHEMA),
            "purpose": {"enum": ["episode", "kit_proof"]},
            "protocol": "sha256",
            "read": "ref",
            "studio_lock": "ref",
            "show_view": "ref",
            "fps": _RATIONAL,
            "frames": "int",
            "samples": "int",
            "resolution": {"tuple": ["int", "int"]},
            "refs_a": _list(_obj({"id": "str", "sha256": "sha256"})),
            "files": _list(
                _obj({"path": "str", "sha256": "sha256", "role": {"enum": _BUNDLE_ROLES}, "kind": _nullable("str")}),
                1,
            ),
        }
    ),
    INTENT_LEDGER_SCHEMA: _obj(
        {
            "schema": _const(INTENT_LEDGER_SCHEMA),
            "episode": "str",
            "read": "ref",
            "intents": _list(
                _obj(
                    {
                        "id": "str",
                        "kind": "str",
                        "from_ref": _nullable("str"),
                        "sample": "int",
                        "frame": "int",
                        "end_sample": _nullable("int"),
                        "end_frame": _nullable("int"),
                        "priority": {"enum": ["must", "should"]},
                        "fate": {"enum": ["native", "baked", "gap"]},
                        "target": "str",
                        "value": "any",
                        "asset_path": _nullable("str"),
                        "fallback": "any",
                        "check": _obj({"signal": "str", "tol_ms": "num"}),
                    }
                )
            ),
        }
    ),
    STUDIO_LOCK_SCHEMA: _obj(
        {
            "schema": _const(STUDIO_LOCK_SCHEMA),
            "studio_commit": "str",
            "engine_subtree_sha256": "sha256",
            "protocol": "sha256",
            "blender_digest": "str",
            "capability_report": _nullable("ref"),
            "lab_remeasured_probes": _nullable("ref"),
            "frame_offset": "int",
            "engines": _list("str"),
            "enums": {"map": _list("str")},
            "verb_durations": {"map": {"map": {"map": "num"}}},
            "features": {"map": _FEATURE_STATUS},
            "studio_releases": {"map": "ref"},
        }
    ),
    CAPABILITY_SCHEMA: _obj(
        {
            "schema": _const(CAPABILITY_SCHEMA),
            "studio_commit": "str",
            "engine_subtree_sha256": "sha256",
            "protocol": "sha256",
            "blender_digest": _nullable("str"),
            "frame_offset": "int",
            "engines": _list("str"),
            "enums": {"map": _list("str")},
            "t_min_table": {"map": {"map": {"map": "num"}}},
            "features": {"map": _FEATURE_STATUS},
            "probes": _list(
                _obj(
                    {
                        "id": "str",
                        "feature": "str",
                        "level": {"enum": ["L0", "L1", "L2"]},
                        "status": _FEATURE_STATUS,
                        "measured": "any",
                        "artifact": _nullable("str"),
                        "artifact_sha256": _nullable("sha256"),
                    }
                )
            ),
        }
    ),
    GO_SCHEMA: _obj(
        {
            "schema": _const(GO_SCHEMA),
            "bundle": "ref",
            "run": "str",
            "previs": "ref",
            "decision": "str",
            "by": _const("owner"),
        }
    ),
    STOP_SCHEMA: _obj(
        {
            "schema": _const(STOP_SCHEMA),
            "bundle": "ref",
            "run": "str",
            "reason": "str",
            "by": {"enum": ["owner", "lab"]},
        }
    ),
    RECEIPT_SCHEMA: _obj(
        {
            "schema": _const(RECEIPT_SCHEMA),
            "bundle": "ref",
            "run": "str",
            "studio_commit": "str",
            "engine_subtree_sha256": "sha256",
            "path": {"enum": ["handoff", "kit_proof"]},
            "device": "str",
            "blender": _nullable("str"),
            "capability": _nullable("ref"),
            "build": "ref",
            "previs": "ref",
            "go": _nullable("ref"),
            "frame_offset": "int",
            "frames": "int",
            "samples": "int",
            "releases": {"map": "ref"},
            "masters": {"map": "ref"},
            "epochs": _list("int"),
            "net_isolation": {"enum": ["netns", "audit_hook"]},
            "workspace_isolation": {"enum": ["credential", "sandbox_allowlist"]},
            "degradations": _list(_obj({"shot": "str", "step": "int", "action": "str", "detail": "str"})),
            "files": _list(_obj({"path": "str", "sha256": "sha256"})),
            "gaps_hit": _list("str"),
        }
    ),
    AV_PARITY_SCHEMA: _obj(
        {
            "schema": _const(AV_PARITY_SCHEMA),
            "fps": _RATIONAL,
            "frames_expected": "int",
            "frames_decoded": "int",
            "samples_expected": "int",
            "samples_decoded": "int",
            "audio_tail_dbfs": "num",
            "lag_samples": "int",
            "decoded_true_peak_dbtp": "num",
            "cut_frames_checked": _list("int"),
            "cut_frames_mismatched": _list("int"),
            "ok": "bool",
        }
    ),
    FEEDBACK_SCHEMA: _obj(
        {
            "schema": _const(FEEDBACK_SCHEMA),
            "show": "str",
            "episode": "str",
            "items": _list(
                _obj(
                    {
                        "department": {"enum": _FINISH_DEPTS},
                        "symptom": "str",
                        "medium": "str",
                        "engine": "str",
                        "severity": {"enum": ["minor", "major"]},
                        "note_untrusted": "str",
                    }
                )
            ),
        }
    ),
    SHOW_MASTERS_SCHEMA: _obj(
        {
            "schema": _const(SHOW_MASTERS_SCHEMA),
            "show": "str",
            "masters": _list(
                _obj(
                    {
                        "id": "str",
                        "kind": {"enum": ["actor", "set", "prop"]},
                        "path": "str",
                        "sha256": "sha256",
                        "height_m": _nullable("num"),
                    }
                )
            ),
        }
    ),
    REF_A_PROFILE_SCHEMA: _obj(
        {
            "schema": _const(REF_A_PROFILE_SCHEMA),
            "id": "str",
            "sha256": "sha256",
            "cadence": {"oneof": ["int", _const("mixed")]},
            "shade_bands": "int",
            "line_px_at_1080": "num",
            "terminator_softness": "num",
            "bloom": "num",
        }
    ),
    ACTION_PORT_SCHEMA: _obj(
        {
            "schema": _const(ACTION_PORT_SCHEMA),
            "entries": _list(
                _obj(
                    {
                        "rig": "str",
                        "verb": "str",
                        "object_class": "str",
                        "sockets": _list("str"),
                        "phases_ms": _obj(
                            {"anticipate": "int", "contact": "int", "operate": "int", "release": "int", "settle": "int"}
                        ),
                        "d_max_m": "num",
                        "a_max_m_s2": "num",
                        "walk_ms_per_m": "num",
                    }
                )
            ),
        }
    ),
    ANCHOR_PACK_SCHEMA: _obj(
        {
            "schema": _const(ANCHOR_PACK_SCHEMA),
            "show": "str",
            "mode": "str",
            "anchors": _list(
                _obj(
                    {
                        "id": "str",
                        "function": "str",
                        "groups": "int",
                        "covers": _list({"tuple": ["str", "str"]}),
                        "events": _list(_obj({"at_ms": "int", "class": "str", "what": "str"})),
                        "directives": _list("str"),
                        "dynamics": _obj(
                            {
                                "gaze_lead_ms": "num",
                                "reaction_delay_ms": "num",
                                "settle_damping": "num",
                                "anticipation_frac": "num",
                            }
                        ),
                        "applies_to": _list("str"),
                        "never": _list("str"),
                        "origin": {"enum": ["witnessed", "house", "absent"]},
                        "preview": _nullable(_obj({"file": "str", "sha256": "sha256"})),
                    }
                )
            ),
        }
    ),
    PACKAGE_COMPLETE_SCHEMA: _obj(
        {
            "schema": _const(PACKAGE_COMPLETE_SCHEMA),
            "package_sha256": "sha256",
            "files": _list(_obj({"path": "str", "sha256": "sha256", "md5": "str", "bytes": "int"})),
        }
    ),
}


class ForbiddenTransferError(StudioError, ImportError):
    """A companion-repository module or code artifact attempted to cross the wire boundary."""

    default_code = "ERR_FORBIDDEN_TRANSFER"
    default_exit_code = 2


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _fail(path: str, msg: str) -> None:
    raise SchemaError(f"{path}: {msg}", code="ERR_SCHEMA", details={"path": path})


def _check(spec: Any, value: Any, path: str) -> None:
    if isinstance(spec, str):
        if spec == "any":
            return
        if spec == "str":
            if not isinstance(value, str):
                _fail(path, "expected string")
        elif spec == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                _fail(path, "expected integer")
        elif spec == "num":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                _fail(path, "expected number")
        elif spec == "bool":
            if not isinstance(value, bool):
                _fail(path, "expected boolean")
        elif spec == "sha256":
            if not isinstance(value, str) or not _HEX64.fullmatch(value):
                _fail(path, "expected 64-hex sha256")
        elif spec == "ref":
            if not isinstance(value, str) or not _REF.fullmatch(value):
                _fail(path, "expected 'sha256:<64-hex>' reference")
        else:  # pragma: no cover - spec authoring error
            raise SchemaError(f"Unknown scalar spec {spec!r}")
        return
    if "enum" in spec:
        if isinstance(value, bool) or value not in spec["enum"]:
            _fail(path, f"expected one of {spec['enum']!r}, got {value!r}")
        return
    if "nullable" in spec:
        if value is not None:
            _check(spec["nullable"], value, path)
        return
    if "oneof" in spec:
        for alt in spec["oneof"]:
            try:
                _check(alt, value, path)
                return
            except SchemaError:
                continue
        _fail(path, "matched no alternative")
    if "list" in spec:
        if not isinstance(value, list):
            _fail(path, "expected array")
        if len(value) < int(spec.get("min", 0)):
            _fail(path, f"expected >= {spec['min']} items")
        for idx, item in enumerate(value):
            _check(spec["list"], item, f"{path}[{idx}]")
        return
    if "tuple" in spec:
        if not isinstance(value, list) or len(value) != len(spec["tuple"]):
            _fail(path, f"expected {len(spec['tuple'])}-element array")
        for idx, (sub, item) in enumerate(zip(spec["tuple"], value)):
            _check(sub, item, f"{path}[{idx}]")
        return
    if "map" in spec:
        if not isinstance(value, dict):
            _fail(path, "expected object")
        for key, item in value.items():
            _check(spec["map"], item, f"{path}.{key}")
        return
    if "object" in spec:
        if not isinstance(value, dict):
            _fail(path, "expected object")
        fields: dict[str, Any] = spec["object"]
        optional = set(spec.get("optional", ()))
        extra = sorted(set(value) - set(fields))
        if extra:
            _fail(path, f"unexpected keys {extra!r} (additionalProperties: false)")
        for key, sub in fields.items():
            if key not in value:
                if key in optional:
                    continue
                _fail(path, f"missing required key {key!r}")
            _check(sub, value[key], f"{path}.{key}")
        return
    raise SchemaError(f"Unknown spec form at {path}: {spec!r}")  # pragma: no cover


def validate(schema: str, doc: Any) -> dict[str, Any]:
    """Validate ``doc`` strictly against wire ``schema`` (closed objects); return it unchanged."""
    spec = WIRE_SPECS.get(schema)
    if spec is None:
        raise SchemaError(f"Unknown wire schema {schema!r}", code="ERR_SCHEMA")
    if not isinstance(doc, dict) or doc.get("schema") != schema:
        raise SchemaError(
            f"Document schema {doc.get('schema') if isinstance(doc, dict) else None!r} != {schema!r}",
            code="ERR_SCHEMA",
        )
    _check(spec, doc, schema)
    return doc


def samples_for(frames: int, fps: tuple[int, int] | list[int]) -> int:
    """Exact ``48 kHz`` master sample count ``S = (F * 48000 * den) // num``."""
    num, den = int(fps[0]), int(fps[1])
    if num <= 0 or den <= 0 or int(frames) < 0:
        raise SchemaError(f"Invalid clock frames={frames} fps={fps}", code="ERR_CLOCK")
    return (int(frames) * SAMPLE_RATE * den) // num


# ---------------------------------------------------------------------------
# protocol.lock
# ---------------------------------------------------------------------------


def schema_digests() -> dict[str, str]:
    return {name: canonical_sha256(spec) for name, spec in sorted(WIRE_SPECS.items())}


def build_lock() -> dict[str, Any]:
    return {"protocol_version": PROTOCOL_VERSION, "schemas_sha256": schema_digests()}


def lock_bytes(lock: dict[str, Any] | None = None) -> bytes:
    return canonical_json_bytes(build_lock() if lock is None else lock) + b"\n"


def write_lock(path: Path | str = LOCK_PATH) -> str:
    data = lock_bytes()
    Path(path).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def verify_protocol_lock(path: Path | str = LOCK_PATH) -> str:
    """Recompute every spec digest and compare against ``protocol.lock``; return the lock SHA-256.

    Raises ``IntegrityError(code='ERR_PROTOCOL_DRIFT')`` on any mismatch.
    """
    p = Path(path)
    if not p.is_file():
        raise IntegrityError(f"protocol.lock missing: {p}", code="ERR_PROTOCOL_DRIFT")
    raw = p.read_bytes()
    on_disk = parse_json_strict(raw, label=str(p))
    expected = build_lock()
    if on_disk != expected or raw != lock_bytes(expected):
        drift = sorted(
            k
            for k in set(expected["schemas_sha256"]) | set((on_disk or {}).get("schemas_sha256", {}) or {})
            if expected["schemas_sha256"].get(k) != ((on_disk or {}).get("schemas_sha256") or {}).get(k)
        )
        raise IntegrityError(
            "Wire schema specs drifted from protocol.lock",
            code="ERR_PROTOCOL_DRIFT",
            details={"drifted": drift},
        )
    return hashlib.sha256(raw).hexdigest()


def protocol_lock_sha256() -> str:
    """SHA-256 of the verified ``protocol.lock`` bytes (the bundle ``protocol`` field)."""
    return verify_protocol_lock()


# ---------------------------------------------------------------------------
# Forbidden-transfer guards (static AST + runtime sys.meta_path)
# ---------------------------------------------------------------------------


def is_forbidden_module(name: str) -> bool:
    return str(name or "").split(".")[0].lower() in FORBIDDEN_TRANSFER_ROOTS


def scan_python_source(src: str, label: str = "<source>") -> list[str]:
    """Return ``label:lineno -> module`` hits for forbidden companion imports in ``src``."""
    try:
        tree = ast.parse(src, label)
    except SyntaxError:
        return []
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            hits += [f"{label}:{node.lineno} -> {a.name}" for a in node.names if is_forbidden_module(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and is_forbidden_module(node.module or ""):
            hits.append(f"{label}:{node.lineno} -> {node.module}")
    return hits


def check_python_file(path: Path | str) -> None:
    p = Path(path)
    if p.suffix.lower() != ".py":
        return
    hits = scan_python_source(p.read_text(encoding="utf-8", errors="ignore"), p.name)
    if hits:
        raise ForbiddenTransferError(f"Forbidden companion import: {hits[0]}", details={"hits": hits})


class _ForbiddenTransferFinder(importlib.abc.MetaPathFinder):
    """``sys.meta_path`` finder that refuses to import any companion-repository module."""

    marker = "studio-forbidden-transfer-finder/v1"

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> None:  # noqa: D401
        if is_forbidden_module(fullname):
            raise ForbiddenTransferError(
                f"Import of companion module {fullname!r} is forbidden (data crosses; code never crosses)",
                details={"module": fullname},
            )
        return None


def install_import_blocker() -> bool:
    """Install the runtime blocker at the front of ``sys.meta_path`` (idempotent). Returns True if newly installed."""
    for finder in sys.meta_path:
        if getattr(finder, "marker", None) == _ForbiddenTransferFinder.marker:
            return False
    sys.meta_path.insert(0, _ForbiddenTransferFinder())
    loaded = sorted(m for m in sys.modules if is_forbidden_module(m))
    if loaded:
        raise ForbiddenTransferError(f"Companion modules already imported: {loaded}", details={"modules": loaded})
    return True


def uninstall_import_blocker() -> None:
    sys.meta_path[:] = [f for f in sys.meta_path if getattr(f, "marker", None) != _ForbiddenTransferFinder.marker]


if __name__ == "__main__":  # pragma: no cover - maintenance entry point
    if "--write-lock" in sys.argv[1:]:
        print(write_lock())
    else:
        print(verify_protocol_lock())
