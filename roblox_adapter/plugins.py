"""Register Town/Roblox rig families and creature performances with the core registries.

Importing ``roblox_adapter`` runs this module. Heavy rig code is imported only
when a scene actually uses it.
"""
from __future__ import annotations

from motion_engine.plugins import CreatureProvider, register_creature_provider
from rigging_engine.native_armature import register_rig_plugin


def _starter_bind(scene, actor, spec):
    from rigging_engine.starter_profile import bind_actor

    return bind_actor(scene, actor, spec)


def _starter_install(bpy, scene, rigs, data, report, *, roles, bake_path=None, prop_roots=None, **_):
    from rigging_engine.starter_blender import install

    update, starter_report, contact_report, dynamics_report = install(bpy, scene, rigs, data, bake_path, prop_roots)
    if report is not None:
        if starter_report:
            report["starter_rigs"] = starter_report
        if contact_report:
            report["contact_craft"] = contact_report
        if dynamics_report:
            report["component_dynamics"] = dynamics_report
    return update


def _starter_finalize(scene, placements):
    from rigging_engine.contact_craft import configure

    configure(scene, placements)


def _starter_prepare(actors, raw):
    from rigging_engine.starter_profile import enable_faces

    enable_faces(actors, raw)


def _dog_sample(tracks, t):
    from .creature_motion import sample

    return sample(tracks, t)


def _dog_face(t, identity, tracks=(), local_t=None):
    from .creature_motion import face_pose

    return face_pose(t, identity, tracks, local_t)


def register_plugins() -> None:
    from .creature_motion import ACTIONS

    register_rig_plugin(
        "starter", _starter_bind, _starter_install, finalize_fn=_starter_finalize, prepare_fn=_starter_prepare
    )
    register_creature_provider(
        CreatureProvider(
            style="dog",
            actions=frozenset(ACTIONS),
            sample=_dog_sample,
            pose_key="dog_pose",
            face=_dog_face,
            face_key="dog_face",
        )
    )
