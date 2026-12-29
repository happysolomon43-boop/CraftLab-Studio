"""Apply a StyleProfile to the opened shot scene, just before it renders.

Changes live only in the render worker's memory; the pinned ``.blend`` is never
saved. Anything that cannot be restyled faithfully stops the render.
"""
from __future__ import annotations


from studio_core.shot_style import exposure_step
from studio_core.types import need


def _flat_colour(material: object) -> tuple[float, float, float]:
    tree = material.node_tree if material is not None and material.use_nodes else None
    if tree is None:
        need(material is not None, "A visible mesh has an empty material slot")
        return tuple(material.diffuse_color)[:3]
    node = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    need(node is not None, f"Cannot restyle {material.name}: no Principled BSDF to take its colour from")
    socket = node.inputs['Base Color']
    need(not socket.is_linked, f"Cannot restyle {material.name}: its base colour is textured, "
                               "and a cel shader would discard the texture")
    return tuple(socket.default_value)[:3]


def apply_to_scene(bpy: object, scene: object, profile: dict[str, object], *, styles: object = None,
                   strict: bool = True) -> dict[str, object]:
    """Build the profile's shading and contours on every rendered mesh; returns what was done."""
    if styles is None:
        from look_engine import styles
    unsupported = styles.unsupported_render_rules(profile) if hasattr(styles, 'unsupported_render_rules') else []
    if strict and unsupported:
        need(False, f"StyleProfile {profile.get('profile_id')!r} declares rendering rules not implemented "
                    f"by the shot renderer: {unsupported}")
    plan = styles.style_plan_from_profile(profile)
    record = {'profile_id': profile['profile_id'], 'shading': plan['shading'], 'contour': plan['contour'],
              'exposure_step': exposure_step(profile), 'restyled': [], 'outlined': [], 'dof_disabled': False,
              'unsupported_rules': unsupported}

    camera = scene.camera
    if (profile.get('camera_rules') or {}).get('physical_dof') is False and camera is not None:
        camera.data.dof.use_dof = False
        record['dof_disabled'] = True
    if plan['shading'] != 'cel' and plan['contour'] is None:
        return record

    visible = [ob for ob in scene.objects if not ob.hide_render]
    need(not any(getattr(ob, 'instance_type', 'NONE') == 'COLLECTION' for ob in visible),
         "Cannot restyle collection instances; make the shot's linked subjects overrides first")
    meshes = [ob for ob in visible if ob.type == 'MESH']
    need(bool(meshes), "The style needs shading or contours but the shot renders no mesh")

    made: dict[str, object] = {}
    for ob in meshes:
        if ob.data.library is not None:
            ob.data = ob.data.copy()          # linked mesh data is read-only; a local copy is not
        if plan['shading'] == 'cel':
            need(len(ob.data.materials) > 0, f"Cannot restyle {ob.name}: it has no material")
            uv = 'UVMap' in ob.data.uv_layers
            if not uv and (plan['hatching'] or plan['grain']):
                styles.ensure_rest_position(ob)
            for slot, material in enumerate(list(ob.data.materials)):
                colour = _flat_colour(material)
                key = f'{material.name}|{uv}'
                if key not in made:
                    made[key] = styles.build_cel_shader(
                        bpy, f'{material.name}_cel', colour, bands=plan['bands'], hatching=plan['hatching'],
                        grain=plan['grain'], coordinates='uv' if uv else 'rest')
                ob.data.materials[slot] = made[key]
                if ob.material_slots[slot].link == 'OBJECT':
                    ob.material_slots[slot].material = made[key]
            record['restyled'].append(ob.name)

    if plan['contour'] == 'inverted_hull':
        need(camera is not None, "Contours need the shot camera")
        size = (scene.render.resolution_x, scene.render.resolution_y)
        for ob in meshes:
            styles.add_inverted_hull(bpy, ob, camera, resolution=size, width_px=plan['width_px'])
            record['outlined'].append(ob.name)
    elif plan['contour'] == 'lineart':
        for ob in meshes:
            styles.add_line_art(bpy, scene, ob, crease_deg=plan['crease_deg'], name=f'studio_lineart_{ob.name}')
            record['outlined'].append(ob.name)
    return record
