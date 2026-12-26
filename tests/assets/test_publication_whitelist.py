"""Pure-Python contracts for the shared publication whitelist. No Blender."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from visual_asset_engine.construction import native_publication as N
from visual_asset_engine.construction import publication as P
from visual_asset_engine.interoperability import native as I
from tests.assets.test_publication import fixture
from reference_engine.common import read, digest


class Datablock:
    @property
    def id_data(self):
        return self


def modified(kind, target=None):
    properties = [NS(type='POINTER', identifier='object')]
    return NS(modifiers=[NS(type=kind, object=target, bl_rna=NS(properties=properties))])


class WhitelistTest(unittest.TestCase):
    def test_single_source_of_truth(self):
        self.assertIs(N.MODIFIERS, I.MODIFIERS)
        self.assertLessEqual(set(I.NODE_PROPS), set(N.NODE_PROPS))
        for name in ('PRINCIPLED_VOLUME', 'SHADERTORGB', 'VECT_TRANSFORM', 'BSDF_HAIR_PRINCIPLED'):
            self.assertIn(name, N.NODE_PROPS)

    def test_live_solvers_and_empty_caches_stay_rejected(self):
        solvers = (NS(type='CLOTH', show_viewport=True, show_render=False),
                   NS(type='FLUID', fluid_type='DOMAIN', show_viewport=False, show_render=True))
        for solver in solvers:
            with self.assertRaisesRegex(ValueError, 'Alembic/VDB cache'):
                I.require_local_modifiers(NS(modifiers=[solver]), set())
        with self.assertRaisesRegex(ValueError, 'no cache file'):
            I.require_local_modifiers(NS(modifiers=[NS(type='MESH_SEQUENCE_CACHE', cache_file=None)]), set())
        with self.assertRaisesRegex(ValueError, 'geometry node group'):
            I.require_local_modifiers(NS(modifiers=[NS(type='NODES', node_group=None)]), set())

    def test_modifier_target_must_be_part_of_subject(self):
        cutter = Datablock()
        I.require_local_modifiers(modified('BOOLEAN', cutter), {cutter})
        with self.assertRaisesRegex(ValueError, 'External native modifier dependency'):
            I.require_local_modifiers(modified('BOOLEAN', cutter), set())

    def test_volume_only_material_has_an_output(self):
        def output(surface, volume):
            return [NS(type='OUTPUT_MATERIAL', is_active_output=True,
                       inputs={'Surface': NS(is_linked=surface), 'Volume': NS(is_linked=volume)})]
        self.assertTrue(I.material_output_linked(output(False, True)))
        self.assertTrue(I.material_output_linked(output(True, False)))
        self.assertFalse(I.material_output_linked(output(False, False)))


class PanelSelectorTest(unittest.TestCase):
    def panel(self, factor):
        def socket(node=None, value=None):
            return NS(is_linked=node is not None, default_value=value,
                      links=[NS(from_node=node)] if node else [])
        images = [NS(type='TEX_IMAGE', name=n, image=n) for n in ('Artwork', 'State_0')]
        inputs = [socket(value=factor)] + [socket() for _ in range(7)]
        inputs[6], inputs[7] = socket(images[0]), socket(images[1])
        mix = NS(type='MIX', data_type='RGBA', name='Select_0', inputs=inputs)
        shader = NS(inputs={'Base Color': socket(mix)})
        out = NS(type='OUTPUT_MATERIAL', is_active_output=True,
                 inputs={'Surface': NS(links=[NS(from_node=shader)])})
        class Nodes(list):
            def get(self, name):
                return shader
        material = NS(node_tree=NS(nodes=Nodes([out])))

        class Obj(dict):
            type = 'MESH'
            data = NS(materials=[material])
        return Obj()

    def test_rgba_mix_node_selects_the_active_image(self):
        with patch.object(I, 'image_signature', side_effect=lambda image: {'sha256': image}):
            self.assertEqual(N.content_value(self.panel(0))['image_sha256'], 'Artwork')
            self.assertEqual(N.content_value(self.panel(1))['image_sha256'], 'State_0')


class BudgetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name) / 'work'
        fixture(work, animated=True)  # 3 frames of an 8-vertex cube
        self.receipt = read(work / 'native_receipt.json')
        self.surfaces = read(work / 'surfaces.json')
        self.sha = digest(work / 'model.blend')

    def verify(self):
        P.verify_receipt(self.receipt, self.surfaces, self.sha)

    def test_budget_is_per_frame_not_summed(self):
        with patch.object(P, 'MAX_VERTICES', 10), patch.object(P, 'MAX_TRIANGLES', 14):
            self.verify()

    def test_oversized_frame_and_oversized_sequence_fail(self):
        with patch.object(P, 'MAX_VERTICES', 7), self.assertRaisesRegex(ValueError, 'surface budget'):
            self.verify()
        with patch.object(P, 'MAX_SEQUENCE_VERTICES', 20), self.assertRaisesRegex(ValueError, 'Aggregate'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
