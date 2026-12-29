"""Optional SeriesBible (`CastWardrobeManifest` + shared `WorldBible` sites).

Lazy-imported only when requested for multi-episode productions needing
immutable shared actor, wardrobe, voice, and site identifiers.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

from studio_core.io import SchemaError
from studio_core.sealed import freeze, optional_sha256, thaw
from studio_core.types import need


CAST_TIERS = (
    "core_main",
    "recurring_sidekick",
    "arc_antagonist",
    "rotating_background",
    "one_off_extra",
)


@dataclasses.dataclass(frozen=True)
class CastWardrobeManifest:
    """Immutable per-actor continuity manifest across episodes."""

    actor_id: str
    identity_bible_sha256: str
    outfit_variants: dict[str, str] = dataclasses.field(default_factory=dict)
    hair_variants: dict[str, str] = dataclasses.field(default_factory=dict)
    damage_states: dict[str, str] = dataclasses.field(default_factory=dict)
    voice_id: str | None = None
    cast_tier: str | None = None
    voice_persona: str | None = None

    def __post_init__(self) -> None:
        need(isinstance(self.actor_id, str) and bool(self.actor_id.strip()), "actor_id required")
        optional_sha256(self.identity_bible_sha256, "identity_bible_sha256")
        if self.cast_tier is not None:
            need(self.cast_tier in CAST_TIERS, f"Invalid cast_tier {self.cast_tier!r}; expected {CAST_TIERS}")
        for name in ("outfit_variants", "hair_variants", "damage_states"):
            object.__setattr__(self, name, freeze(getattr(self, name)))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "actor_id": self.actor_id,
            "identity_bible_sha256": self.identity_bible_sha256,
            "outfit_variants": dict(self.outfit_variants),
            "hair_variants": dict(self.hair_variants),
            "damage_states": dict(self.damage_states),
            "voice_id": self.voice_id,
        }
        if self.cast_tier is not None:
            out["cast_tier"] = self.cast_tier
        if self.voice_persona is not None:
            out["voice_persona"] = self.voice_persona
        return out

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "CastWardrobeManifest":
        if not isinstance(doc, dict):
            raise SchemaError("CastWardrobeManifest must be an object")
        return cls(
            actor_id=str(doc["actor_id"]),
            identity_bible_sha256=str(doc.get("identity_bible_sha256", "")),
            outfit_variants=dict(doc.get("outfit_variants") or {}),
            hair_variants=dict(doc.get("hair_variants") or {}),
            damage_states=dict(doc.get("damage_states") or {}),
            voice_id=doc.get("voice_id"),
            cast_tier=doc.get("cast_tier"),
            voice_persona=doc.get("voice_persona"),
        )


@dataclasses.dataclass(frozen=True)
class WorldBible:
    """Shared reusable site IDs, lighting presets, and canonical layouts."""

    sites: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    lighting_presets: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    canonical_layouts: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("sites", "lighting_presets", "canonical_layouts"):
            object.__setattr__(self, name, freeze(getattr(self, name)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "sites": thaw(self.sites),
            "lighting_presets": thaw(self.lighting_presets),
            "canonical_layouts": thaw(self.canonical_layouts),
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "WorldBible":
        if not isinstance(doc, dict):
            raise SchemaError("WorldBible must be an object")
        return cls(
            sites=copy.deepcopy(doc.get("sites") or {}),
            lighting_presets=copy.deepcopy(doc.get("lighting_presets") or {}),
            canonical_layouts=copy.deepcopy(doc.get("canonical_layouts") or {}),
        )


@dataclasses.dataclass(frozen=True)
class SeriesBible:
    """Multi-episode continuity container holding cast, world bibles, arcs, relationships & state carryover."""

    series_id: str
    cast: dict[str, CastWardrobeManifest]
    world_bible: WorldBible
    schema: str = "studio-series-bible/v1"
    arcs: tuple[dict[str, Any], ...] = ()
    relationships: tuple[dict[str, Any], ...] = ()
    incoming_state: dict[str, Any] = dataclasses.field(default_factory=dict)
    outgoing_state: dict[str, Any] = dataclasses.field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "cast", freeze(self.cast))
        validated_arcs = []
        for idx, arc in enumerate(self.arcs or ()):
            need(isinstance(arc, dict), f"arcs[{idx}] must be an object")
            for req in ("arc_id", "arc_kind", "chronology_order"):
                need(req in arc, f"arcs[{idx}] missing required field {req!r}")
            validated_arcs.append(
                freeze(
                    {
                        "arc_id": str(arc["arc_id"]),
                        "arc_kind": str(arc["arc_kind"]),
                        "chronology_order": int(arc["chronology_order"]),
                        "open_threads": list(arc.get("open_threads") or ()),
                    }
                )
            )
        object.__setattr__(self, "arcs", tuple(validated_arcs))

        validated_rels = []
        for idx, rel in enumerate(self.relationships or ()):
            need(isinstance(rel, dict), f"relationships[{idx}] must be an object")
            for req in ("actor_a", "actor_b", "dynamic_role", "status_balance"):
                need(req in rel, f"relationships[{idx}] missing required field {req!r}")
            validated_rels.append(
                freeze(
                    {
                        "actor_a": str(rel["actor_a"]),
                        "actor_b": str(rel["actor_b"]),
                        "dynamic_role": str(rel["dynamic_role"]),
                        "status_balance": str(rel["status_balance"]),
                        "shared_gags": list(rel.get("shared_gags") or ()),
                    }
                )
            )
        object.__setattr__(self, "relationships", tuple(validated_rels))
        object.__setattr__(self, "incoming_state", freeze(dict(self.incoming_state or {})))
        object.__setattr__(self, "outgoing_state", freeze(dict(self.outgoing_state or {})))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema": self.schema,
            "series_id": self.series_id,
            "cast": {k: v.to_dict() for k, v in sorted(self.cast.items())},
            "world_bible": self.world_bible.to_dict(),
        }
        if self.arcs:
            out["arcs"] = [thaw(a) for a in self.arcs]
        if self.relationships:
            out["relationships"] = [thaw(r) for r in self.relationships]
        if self.incoming_state:
            out["incoming_state"] = thaw(self.incoming_state)
        if self.outgoing_state:
            out["outgoing_state"] = thaw(self.outgoing_state)
        return out

    def sha256(self) -> str:
        from studio_core.types import token

        return token(self.to_dict())

    def resolve_actor(
        self,
        actor_id: str,
        *,
        outfit: str | None = None,
        hair: str | None = None,
        damage: str | None = None,
    ) -> dict[str, Any]:
        """Resolve an actor's immutable continuity record with optional variant checks."""
        need(actor_id in self.cast, f"Unknown series actor: {actor_id!r}")
        m = self.cast[actor_id]
        if outfit is not None:
            need(outfit in m.outfit_variants, f"Unknown outfit_variant {outfit!r} for {actor_id!r}")
        if hair is not None:
            need(hair in m.hair_variants, f"Unknown hair_variant {hair!r} for {actor_id!r}")
        if damage is not None:
            need(damage in m.damage_states, f"Unknown damage_state {damage!r} for {actor_id!r}")
        return {
            "actor_id": m.actor_id,
            "identity_bible_sha256": m.identity_bible_sha256,
            "voice_id": m.voice_id,
            "cast_tier": m.cast_tier,
            "voice_persona": m.voice_persona,
            "outfit": m.outfit_variants.get(outfit) if outfit is not None else None,
            "hair": m.hair_variants.get(hair) if hair is not None else None,
            "damage": m.damage_states.get(damage) if damage is not None else None,
        }

    def resolve_site(self, site_id: str, *, lighting_preset: str | None = None) -> dict[str, Any]:
        """Resolve a shared WorldBible site with optional lighting preset."""
        need(site_id in self.world_bible.sites, f"Unknown WorldBible site: {site_id!r}")
        preset = None
        if lighting_preset is not None:
            need(lighting_preset in self.world_bible.lighting_presets, f"Unknown lighting_preset: {lighting_preset!r}")
            preset = copy.deepcopy(self.world_bible.lighting_presets[lighting_preset])
        return {
            "site_id": site_id,
            "site": copy.deepcopy(self.world_bible.sites[site_id]),
            "lighting_preset": preset,
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> "SeriesBible":
        if not isinstance(doc, dict):
            raise SchemaError("SeriesBible must be an object")
        series_id = str(doc.get("series_id", "")).strip()
        need(bool(series_id), "SeriesBible series_id required")
        cast_raw = doc.get("cast") or {}
        cast = {k: CastWardrobeManifest.from_dict(v) for k, v in cast_raw.items()}
        for key, manifest in cast.items():
            need(key == manifest.actor_id, f"SeriesBible cast key {key!r} != actor_id {manifest.actor_id!r}")
        world = WorldBible.from_dict(doc.get("world_bible") or {})
        return cls(
            series_id=series_id,
            cast=cast,
            world_bible=world,
            schema=str(doc.get("schema", "studio-series-bible/v1")),
            arcs=tuple(copy.deepcopy(doc.get("arcs") or ())),
            relationships=tuple(copy.deepcopy(doc.get("relationships") or ())),
            incoming_state=copy.deepcopy(doc.get("incoming_state") or {}),
            outgoing_state=copy.deepcopy(doc.get("outgoing_state") or {}),
        )
