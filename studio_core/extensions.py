"""Capabilities an optional domain adapter provides to core code.

Core never imports an adapter by name. An adapter calls :func:`provide` when it
is imported; core asks by capability and fails closed with the way to enable it.
Adapters named in ``STUDIO_ADAPTERS`` (or passed to :func:`discover`) are
imported on first demand.
"""
from __future__ import annotations

import importlib
import os
import re

_PROVIDERS: dict[str, tuple[str, str]] = {}  # capability -> (adapter package, module)
_MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
HINT = "set STUDIO_ADAPTERS=roblox_adapter"


class AdapterRequired(ValueError):
    """The request needs a domain adapter that is not enabled."""


def provide(capability: str, module: str, *, adapter: str) -> None:
    if not all(_MODULE.fullmatch(str(v)) for v in (capability, module, adapter)):
        raise ValueError("Invalid adapter capability registration")
    owner = _PROVIDERS.get(capability)
    if owner and owner != (adapter, module):
        raise ValueError(f"Capability {capability!r} already provided by {owner[0]}")
    _PROVIDERS[capability] = (adapter, module)


def active_adapters() -> list[str]:
    """Adapter packages registered in this process (pass these to child processes)."""
    return sorted({adapter for adapter, _ in _PROVIDERS.values()})


def discover(names=None) -> None:
    if names is None:
        names = os.environ.get("STUDIO_ADAPTERS", "").split(",")
    for name in (str(n).strip() for n in names):
        if not name:
            continue
        if not _MODULE.fullmatch(name):
            raise ValueError(f"Invalid adapter module name: {name!r}")
        importlib.import_module(name)


def load(capability: str):
    """The module providing ``capability``."""
    if capability not in _PROVIDERS:
        discover()
    if capability not in _PROVIDERS:
        raise AdapterRequired(f"{capability} needs an active adapter ({HINT})")
    return importlib.import_module(_PROVIDERS[capability][1])


def attrs(capability: str, *names: str):
    module = load(capability)
    values = tuple(getattr(module, name) for name in names)
    return values[0] if len(values) == 1 else values


class _Lazy:
    """Module stand-in that resolves on first use; safe to hold at import time."""

    def __init__(self, capability: str):
        object.__setattr__(self, "_capability", capability)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(load(self._capability), name)

    def __setattr__(self, name, value):
        setattr(load(self._capability), name, value)

    def __delattr__(self, name):
        delattr(load(self._capability), name)


def lazy(capability: str) -> _Lazy:
    return _Lazy(capability)


def verify_rig_evidence(data: dict, report: dict) -> None:
    """Render gate for adapter-rigged actors; a no-op for every other scene.

    A scene that carries such actors cannot pass without the adapter that knows
    how to check them.
    """
    if (any("starter" in row for row in data.get("articulated", {}).values())
            or data.get("contact_craft")
            or data.get("physics", {}).get("atelier_secondary")):
        load("starter_profile").render_report(data, report)
