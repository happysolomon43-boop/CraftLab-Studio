"""Zero-vanishing intent accounting: every intent ends up executed, placed or a declared gap.

Upper layers register executors here (downward registration; this module imports
nothing above ``studio_core``). Three independent nets:

1. **Bijective registry.** Every ``intent.kind`` has exactly one executor, checked
   for the whole ledger before anything runs.
2. **Tracing reader.** Contract JSON is handed out as read-only views that record
   which leaves were read. A leaf nobody read and nobody declared informational
   is a silently dropped instruction, so it stops the run.
3. **Post-build verifier.** A separate function per kind re-opens what was built
   and measures it; an executor cannot vouch for itself.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator

from studio_core.io import GateFailureError, SchemaError, canonical_json_bytes, parse_json_strict

LEDGER_SCHEMA = "studio-execution-ledger/v1"
BLANKS = ("ctx.source_token", "ctx.breakdown_sha256", "ctx.style_profile_id", "ctx.timebase_ref")


class CoverageError(GateFailureError):
    default_code = "ERR_UNCONSUMED_FIELD"


def _escape(key: str) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def _unescape(part: str) -> str:
    return part.replace("~1", "/").replace("~0", "~")


# ---- net 2: tracing views ------------------------------------------------------------------
class _Trace:
    def __init__(self) -> None:
        self.read: set[str] = set()

    def wrap(self, value: Any, pointer: str) -> Any:
        if isinstance(value, dict) and value:
            return TracingDict(value, pointer, self)
        if isinstance(value, list) and value:
            return TracingList(value, pointer, self)
        self.read.add(pointer)                        # a leaf (or empty container) counts once handed out
        return copy.deepcopy(value)


class TracingDict(Mapping):
    """A read-only mapping. ``len``, ``in`` and ``keys`` do not count as reading a value."""

    def __init__(self, data: dict[str, Any], pointer: str, trace: _Trace):
        self._data, self._pointer, self._trace = data, pointer, trace

    def __getitem__(self, key: str) -> Any:
        return self._trace.wrap(self._data[key], f"{self._pointer}/{_escape(key)}")

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


class TracingList(Sequence):
    def __init__(self, data: list, pointer: str, trace: _Trace):
        self._data, self._pointer, self._trace = data, pointer, trace

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self._data)))]
        if index < 0:
            index += len(self._data)
        if not 0 <= index < len(self._data):
            raise IndexError(index)
        return self._trace.wrap(self._data[index], f"{self._pointer}/{index}")

    def __len__(self) -> int:
        return len(self._data)


def _leaves(value: Any, pointer: str) -> Iterator[str]:
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from _leaves(item, f"{pointer}/{_escape(key)}")
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from _leaves(item, f"{pointer}/{index}")
    else:
        yield pointer


def _matches(pattern: list[str], parts: list[str]) -> bool:
    """``*`` is one segment, ``**`` any number; a pattern also covers everything beneath it."""
    if not pattern:
        return True
    if pattern[0] == "**":
        return any(_matches(pattern[1:], parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and pattern[0] in ("*", parts[0]) and _matches(pattern[1:], parts[1:])


class Contracts:
    """The bundle's ``role == "contract"`` JSON documents, traced as one tree."""

    def __init__(self, documents: dict[str, Any], informational: Iterable[str] = ()):
        self._documents = {name: parse_json_strict(canonical_json_bytes(doc), label=name)
                           for name, doc in documents.items()}
        self._trace = _Trace()
        self._informational = [p.split("#", 1) for p in ("*#/**/schema", "*#/**/notes", *informational)]
        if any(len(p) != 2 for p in self._informational):
            raise SchemaError("informational patterns look like 'file.json#/pointer'")

    @property
    def names(self) -> list[str]:
        return sorted(self._documents)

    def document(self, name: str) -> Any:
        if name not in self._documents:
            raise SchemaError(f"No contract document {name!r}", code="ERR_CONTRACT_TARGET")
        return self._trace.wrap(self._documents[name], f"{name}#")

    def _locate(self, target: str) -> tuple[str, list[str]]:
        name, separator, pointer = target.partition("#")
        if not separator or (pointer and not pointer.startswith("/")):
            raise SchemaError(f"Intent target {target!r} is not 'file.json#/pointer'", code="ERR_CONTRACT_TARGET")
        return name, [_unescape(p) for p in pointer.split("/")[1:]]

    def exists(self, target: str) -> bool:
        name, parts = self._locate(target)
        node = self._documents.get(name)
        for part in parts:
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                node = node[int(part)]
            else:
                return False
        return name in self._documents

    def read(self, target: str) -> Any:
        """The value at ``file.json#/pointer``, marked as consumed where it is a leaf."""
        if not self.exists(target):
            raise SchemaError(f"Intent target {target!r} does not exist", code="ERR_CONTRACT_TARGET")
        name, parts = self._locate(target)
        node = self.document(name)
        for part in parts:
            node = node[int(part)] if isinstance(node, TracingList) else node[part]
        return node

    def consume(self, target: str) -> None:
        """Mark a whole subtree as accounted for (only for rows recorded as declared gaps)."""
        if not self.exists(target):
            raise SchemaError(f"Intent target {target!r} does not exist", code="ERR_CONTRACT_TARGET")
        name, parts = self._locate(target)
        node: Any = self._documents[name]
        for part in parts:
            node = node[int(part)] if isinstance(node, list) else node[part]
        base = f"{name}#" + "".join(f"/{_escape(p)}" for p in parts)
        self._trace.read.update(_leaves(node, base))

    def unconsumed(self) -> list[str]:
        missed = []
        for name, document in sorted(self._documents.items()):
            for pointer in _leaves(document, f"{name}#"):
                if pointer in self._trace.read:
                    continue
                file, path = pointer.split("#", 1)
                parts = [_unescape(p) for p in path.split("/")[1:]]
                if not any(want in ("*", file) and _matches(pattern.split("/")[1:], parts)
                           for want, pattern in self._informational):
                    missed.append(pointer)
        return missed


# ---- net 1 and 3: registry, dispatch, verification ------------------------------------------------
Execute = Callable[[dict[str, Any], Contracts, Any], dict[str, Any]]
Verify = Callable[[dict[str, Any], dict[str, Any], Any], "tuple[bool, Any]"]


@dataclass(frozen=True)
class Executor:
    kind: str
    execute: Execute
    verify: Verify
    fallback: Execute | None = None


class ExecutorRegistry:
    def __init__(self) -> None:
        self._executors: dict[str, Executor] = {}

    def register(self, kind: str, execute: Execute, verify: Verify, *, fallback: Execute | None = None) -> None:
        if not kind or kind in self._executors:
            raise SchemaError(f"Intent kind {kind!r} already has its executor", code="ERR_EXECUTOR_CONFLICT")
        if not callable(execute) or not callable(verify) or verify is execute or verify is fallback:
            raise SchemaError(f"{kind}: needs an executor and a separate verifier", code="ERR_EXECUTOR_CONFLICT")
        self._executors[kind] = Executor(kind, execute, verify, fallback)

    def kinds(self) -> list[str]:
        return sorted(self._executors)

    def check(self, intents: list[dict[str, Any]], contracts: Contracts) -> None:
        """Everything that can be refused before any work is done."""
        ids = [i["id"] for i in intents]
        if len(ids) != len(set(ids)):
            raise SchemaError("Intent ids must be unique")
        unknown = sorted({i["kind"] for i in intents} - set(self._executors))
        if unknown:
            raise GateFailureError(f"No executor for intent kind(s): {', '.join(unknown)}", code="ERR_UNKNOWN_INTENT",
                                   details={"kinds": unknown})
        must = [i["id"] for i in intents if i["fate"] == "gap" and i["priority"] == "must"]
        if must:
            raise GateFailureError(f"must-priority intents declared as gaps: {must}", code="ERR_MUST_GAP")
        missing = [i["id"] for i in intents if i["fate"] != "gap" and not contracts.exists(i["target"])]
        if missing:
            raise SchemaError(f"Intent target missing from the contracts for {missing}", code="ERR_CONTRACT_TARGET")

    def dispatch(self, intents: list[dict[str, Any]], contracts: Contracts, context: Any = None,
                 *, require_full_read: bool = True) -> dict[str, Any]:
        """Run every intent in ledger order and return the ``studio-execution-ledger/v1``."""
        self.check(intents, contracts)
        rows: list[dict[str, Any]] = []
        gaps: list[dict[str, Any]] = []
        for intent in intents:
            executor = self._executors[intent["kind"]]
            row = {"id": intent["id"], "kind": intent["kind"], "fate": intent["fate"],
                   "priority": intent["priority"], "result": None}
            if intent["fate"] == "gap":
                run = executor.fallback if intent["fallback"] is not None else None
                if run is not None:
                    row["result"] = run(copy.deepcopy(intent), contracts, context)
                row["status"] = "gap"
                gaps.append({"id": intent["id"], "kind": intent["kind"], "fallback_run": run is not None})
                if intent["target"] and contracts.exists(intent["target"]):
                    contracts.consume(intent["target"])          # recorded below, so nothing vanishes
            else:
                row["result"] = executor.execute(copy.deepcopy(intent), contracts, context)
                row["status"] = "executed" if intent["fate"] == "native" else "placed"
            if row["result"] is not None:
                canonical_json_bytes(row["result"])                    # results are evidence: plain JSON only
            rows.append(row)
        if require_full_read:
            self.require_full_read(contracts)
        return {"schema": LEDGER_SCHEMA, "rows": rows, "capability_gaps": gaps}

    @staticmethod
    def require_full_read(contracts: Contracts) -> None:
        missed = contracts.unconsumed()
        if missed:
            raise CoverageError(f"{len(missed)} contract field(s) were never read, first {missed[0]}",
                                details={"fields": missed[:200]})

    def verify(self, intents: list[dict[str, Any]], ledger: dict[str, Any], context: Any = None) -> dict[str, Any]:
        """Net 3: measure what was built. Fails unless every non-gap intent is physically confirmed."""
        by_id = {i["id"]: i for i in intents}
        if sorted(by_id) != sorted(r["id"] for r in ledger["rows"]):
            raise GateFailureError("The execution ledger does not account for every intent",
                                   code="ERR_INTENT_VANISHED")
        failures = []
        for row in ledger["rows"]:
            if row["status"] == "gap":
                row["verified"] = None
                continue
            ok, measured = self._executors[row["kind"]].verify(copy.deepcopy(by_id[row["id"]]),
                                                              copy.deepcopy(row["result"]), context)
            row["verified"], row["measured"] = bool(ok), measured
            if not ok:
                failures.append({"id": row["id"], "kind": row["kind"], "measured": measured})
        if failures:
            raise GateFailureError(f"{len(failures)} intent(s) failed physical verification: "
                                   f"{[f['id'] for f in failures]}", code="ERR_INTENT_UNVERIFIED",
                                   details={"failures": failures})
        return ledger


# ---- score blanks --------------------------------------------------------------------------------
def resolve_blanks(document: Any, context: dict[str, Any]) -> Any:
    """Fill ``{"$blank": "ctx.<name>"}`` from the live source context. Only four names exist."""
    def walk(value: Any, pointer: str) -> Any:
        if isinstance(value, dict):
            if "$blank" in value:
                name = value["$blank"]
                if set(value) != {"$blank"} or name not in BLANKS:
                    raise SchemaError(f"{pointer or '/'}: only {', '.join(BLANKS)} may be left blank",
                                      code="ERR_BLANK")
                key = name.split(".", 1)[1]
                if context.get(key) in (None, ""):
                    raise SchemaError(f"{pointer or '/'}: the context has no {key}", code="ERR_BLANK")
                return copy.deepcopy(context[key])
            return {k: walk(v, f"{pointer}/{_escape(k)}") for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, f"{pointer}/{i}") for i, v in enumerate(value)]
        return value

    return walk(document, "")
