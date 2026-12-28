"""Optional creature-performance providers supplied by domain adapters.

Core motion code never imports an adapter. An adapter registers a provider for
each creature style it animates; scenes that ask for a style with no provider
fail closed instead of rendering a frozen or invented performance.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from typing import Any

from studio_core.types import ident


@dataclasses.dataclass(frozen=True)
class CreatureProvider:
    """Per-frame body (and optional face) performance for one creature style.

    ``sample(tracks, t)`` returns the body pose at beat time ``t``;
    ``face(timeline_t, identity, tracks, local_t)`` returns the facial state.
    """

    style: str
    actions: frozenset[str]
    sample: Callable[[Sequence[dict[str, Any]], float], dict[str, Any]]
    pose_key: str
    face: Callable[..., dict[str, Any]] | None = None
    face_key: str | None = None


_CREATURES: dict[str, CreatureProvider] = {}


def _same_callable(a: Any, b: Any) -> bool:
    # A re-imported adapter module yields new function objects for the same code.
    return a is b or (
        a is not None
        and b is not None
        and (getattr(a, "__module__", None), getattr(a, "__qualname__", None))
        == (getattr(b, "__module__", None), getattr(b, "__qualname__", None))
    )


def register_creature_provider(provider: CreatureProvider) -> CreatureProvider:
    """Register a provider; re-registering the same code is a no-op replacement."""
    ident(provider.style, "creature style")
    if not provider.actions or not callable(provider.sample):
        raise ValueError("Creature provider needs actions and a sample function")
    if (provider.face is None) != (provider.face_key is None):
        raise ValueError("Creature face function and face_key are declared together")
    old = _CREATURES.get(provider.style)
    if old is not None and not (_same_callable(old.sample, provider.sample) and _same_callable(old.face, provider.face)):
        raise ValueError(f"A different creature provider is already registered for {provider.style!r}")
    _CREATURES[provider.style] = provider
    return provider


def unregister_creature_provider(style: str) -> None:
    _CREATURES.pop(style, None)


def creature_provider(style: Any) -> CreatureProvider | None:
    """Provider for a prop style such as ``"dog:brown:collar"`` (head token decides)."""
    return _CREATURES.get(str(style or "").split(":")[0])
