"""Records that carry their own digest: deeply immutable values and strict SHA-256 checks.

A digest only means something if the content cannot drift after it was taken and
a supplied digest is never believed without being recomputed.
"""
from __future__ import annotations

import re
from typing import Any

from .types import need, token

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def optional_sha256(value: Any, label: str) -> str:
    """``""`` means "not bound yet"; anything else must be a real lowercase SHA-256."""
    need(value == "" or value is None or is_sha256(value), f"{label} must be empty or 64 lowercase hex characters")
    return value or ""


class FrozenDict(dict):
    """A ``dict`` that refuses mutation, so it still serialises and type-checks as one."""

    def _refuse(self, *args: Any, **kwargs: Any) -> Any:
        raise TypeError("This record is sealed by its digest; build a new one instead of editing it")

    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse

    def __deepcopy__(self, memo: dict) -> dict:
        return thaw(self)                       # a copy is the caller's own, editable record

    def __reduce__(self):
        return (FrozenDict, (dict(self),))


def freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return FrozenDict({k: freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    return value


def thaw(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: thaw(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(v) for v in value]
    return value


def digest_of(record: dict, field: str = "sha256") -> str:
    """The digest of a record, excluding the field that stores it."""
    return token({k: thaw(v) for k, v in record.items() if k != field})


def verify_seal(record: dict, label: str, field: str = "sha256") -> dict:
    need(isinstance(record, dict) and is_sha256(record.get(field)), f"{label} has no SHA-256 seal")
    need(record[field] == digest_of(record, field), f"{label} was changed after it was sealed (digest mismatch)")
    return record
