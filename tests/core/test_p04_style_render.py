"""The selected medium changes the render configuration and the node construction."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N

from look_engine.shot_style import apply_to_scene
from studio_core import shot_style as S
from studio_core.sealed import digest_of


def profile(medium='cel', **change):
    base = {'profile_id': f'style_{medium}', 'medium': medium, 'framerate_cadence': 'on-2s',
            'animation_rules': {'exposure_cadence': 'on-2s'}, 'camera_rules': {'physical_dof': False},
            'post_rules': {}, 'lighting_rules': {}}
    return {**base, **change}


class Styles:
    """Records which builders the profile asked for."""

    def __init__(self, shading='cel', contour='inverted_hull'):
        self.plan = {'shading': shading, 'contour': contour, 'bands': (), 'hatching': None, 'grain': 0.0,
                     'width_px': 2.0, 'crease_deg': 140.0}
        self.calls = []

    def style_plan_from_profile(self, _):
        return self.plan

    def build_cel_shader(self, bpy, name, colour, **_):
        self.calls.append(('cel', name, colour))
        return N(name=name)

    def add_inverted_hull(self, bpy, ob, camera, **kw):
        self.calls.append(('hull', ob.name, kw['width_px']))


class Data:
    def __init__(self, materials, library=None):
        self.materials, self.library, self.uv_layers = list(materials), library, {'UVMap'}

    def copy(self):
        return Data(self.materials)


def scene(linked=False, textured=False):
    socket = N(is_linked=textured, default_value=(0.5, 0.2, 0.1, 1.0))
    mat = N(name='skin', use_nodes=True, node_tree=N(nodes=[N(type='BSDF_PRINCIPLED', inputs={'Base Color': socket})]))
    ob = N(name='body', type='MESH', hide_render=False, instance_type='NONE', material_slots=[N(link='DATA')],
           data=Data([mat], library='//lib.blend' if linked else None))
    camera = N(data=N(dof=N(use_dof=True)))
    return N(objects=[ob], camera=camera, render=N(resolution_x=1920, resolution_y=1080)), ob


class Configuration(unittest.TestCase):
    def test_cadence_and_view_transform(self):
        self.assertEqual(2, S.exposure_step(profile()))
        self.assertEqual([10, 10, 12, 12], [S.held_frame(f, 10, 2) for f in range(10, 14)])
        color = S.color_for(profile(post_rules={'view_transform': 'Filmic'}), {'view_transform': 'AgX', 'look': 'None'})
        self.assertEqual({'view_transform': 'Filmic', 'look': 'None'}, color)
        with self.assertRaises(ValueError):
            S.color_for(profile(post_rules={'view_transform': 'AgX'},
                                lighting_rules={'view_transform': 'Standard'}), {})

    def test_edited_blocks_and_breakdowns_are_refused(self):
        block = S.style_block(profile())
        block['profile']['medium'] = 'realistic_3d'
        with self.assertRaisesRegex(ValueError, 'changed'):
            S.check_block(block)
        with tempfile.TemporaryDirectory() as temp:
            record = {'style_profile': profile(), 'shot_styles': {'1': profile('painterly_npr')},
                      'shots': [{'shot_id': 0}, {'shot_id': 1}]}
            record['sha256'] = digest_of(record)
            path = Path(temp) / S.BREAKDOWN_NAME
            path.write_text(json.dumps(record))
            self.assertEqual('cel', S.project_style(temp, '0')['profile']['medium'])
            self.assertEqual('painterly_npr', S.project_style(temp, '1')['profile']['medium'])
            record['style_profile']['medium'] = 'voxel'
            path.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                S.project_style(temp, '0')

    def test_overrides_the_renderer_cannot_honour_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / S.BREAKDOWN_NAME

            def seal(**change):
                record = {'style_profile': profile(), 'shots': [{'shot_id': 0}], **change}
                path.write_text(json.dumps({**record, 'sha256': digest_of(record)}))

            seal(shot_styles={'0': profile('painterly_npr')})
            with self.assertRaisesRegex(ValueError, 'not in the breakdown'):
                S.project_style(temp, 'sh010')
            seal(asset_styles={'cup': profile(shading_model='pbr_ggx')})
            with self.assertRaisesRegex(ValueError, "Per-asset.*cup"):
                S.project_style(temp, '0')


class Construction(unittest.TestCase):
    def test_cel_builds_shaders_contours_and_disables_dof(self):
        shot, ob = scene(linked=True)
        styles = Styles()
        record = apply_to_scene(None, shot, profile(), styles=styles)
        self.assertEqual(['cel', 'hull'], [c[0] for c in styles.calls])
        self.assertEqual('skin_cel', ob.data.materials[0].name)
        self.assertIsNone(ob.data.library)
        self.assertFalse(shot.camera.data.dof.use_dof)
        self.assertEqual((['body'], ['body'], 2), (record['restyled'], record['outlined'], record['exposure_step']))

    def test_pbr_builds_nothing(self):
        shot, ob = scene()
        styles = Styles('pbr', None)
        apply_to_scene(None, shot, profile('realistic_3d', camera_rules={'physical_dof': True}), styles=styles)
        self.assertEqual([], styles.calls)
        self.assertTrue(shot.camera.data.dof.use_dof)

    def test_a_textured_material_stops_the_render(self):
        shot, _ = scene(textured=True)
        with self.assertRaisesRegex(ValueError, 'textured'):
            apply_to_scene(None, shot, profile(), styles=Styles())


if __name__ == '__main__':
    unittest.main()
