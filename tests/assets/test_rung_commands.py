"""P05.3: the rung and sculpt commands, pure validation and the live S0-S5 ladder."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import settings
from visual_asset_engine.modeling.sculpt_pipeline import rung_host, rungs

GRAPH = {'schema': 'studio-subject-graph/v1', 'subject_id': 'blob', 'nodes': [
    {'part_id': 'torso', 'geometry_role': 'deforming_hero', 'symmetry_side': 'C'}], 'edges': []}
try:
    import bpy
except ImportError:
    bpy = None


BRIEF = {'schema': rungs.BRIEF_SCHEMA, 'description': 'a plain test subject, one torso', 'height_m': 1.6}


def write(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


class ValidationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.graph = write(self.root / 'graph.json', GRAPH)
        self.brief = write(self.root / 'brief.json', BRIEF)

    def test_out_of_order_rung_is_refused_before_blender_runs(self):
        with patch.object(rung_host, '_run') as run, self.assertRaisesRegex(ValueError, 'cannot follow'):
            rung_host.submit(self.root / 'a', 'blob', 'S2', subject_graph=self.graph, blend=self.graph)
        run.assert_not_called()

    def test_graph_must_describe_the_asset(self):
        with self.assertRaisesRegex(ValueError, 'different subject'):
            rung_host.submit(self.root / 'a', 'other', 'S0', subject_graph=self.graph)

    def test_s0_records_the_graph_without_blender(self):
        with patch.object(rung_host, '_run') as run:
            entry = rung_host.submit(self.root / 'a', 'blob', 'S0', subject_graph=self.graph, brief=self.brief)
        run.assert_not_called()
        self.assertEqual((entry['passed'], entry['current_rung']), (True, 'S0'))
        self.assertIn('brief_sha256', entry)

    def test_s0_needs_a_brief_with_a_metric_height(self):
        with self.assertRaisesRegex(ValueError, 'needs --brief'):
            rung_host.submit(self.root / 'a', 'blob', 'S0', subject_graph=self.graph)
        bad = write(self.root / 'bad.json', {**BRIEF, 'height_m': 0})
        with self.assertRaisesRegex(ValueError, 'height_m'):
            rung_host.submit(self.root / 'a', 'blob', 'S0', subject_graph=self.graph, brief=bad)

    def test_a_rewritten_brief_is_rejected(self):
        entry = rung_host.submit(self.root / 'a', 'blob', 'S0', subject_graph=self.graph, brief=self.brief)
        write(Path(entry['evidence']) / 'brief.json', {**BRIEF, 'height_m': 9})
        with self.assertRaisesRegex(ValueError, 'brief changed'):
            rung_host.submit(self.root / 'a', 'blob', 'S1', subject_graph=self.graph, blend=self.graph)

    def test_bad_stroke_is_refused(self):
        recipe = write(self.root / 's.json', {'schema': rung_host.STROKES_SCHEMA, 'strokes': [
            {'object': 'torso', 'kind': 'melt', 'center': [0, 0, 0], 'radius': 1}]})
        with self.assertRaisesRegex(ValueError, 'Stroke kind'):
            rung_host.sculpt_brush(recipe, recipe, self.root / 'out.blend')


@unittest.skipUnless(bpy and settings.blender_exe(required=False), 'needs bpy and a Blender executable')
class LiveLadderTests(unittest.TestCase):
    def build(self, path):
        """A UV-mapped, skinned, subdivided box with a two-bone armature, loose in the scene."""
        import bmesh
        from visual_asset_engine import uv_bake
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        mesh = bpy.data.meshes.new('torso')
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1)
        bmesh.ops.scale(bm, vec=(0.5, 0.3, 1.6), verts=bm.verts)
        bmesh.ops.translate(bm, vec=(0, 0, 0.8), verts=bm.verts)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=7, use_grid_fill=True)
        bm.to_mesh(mesh)
        bm.free()
        torso = bpy.data.objects.new('torso', mesh)
        scene.collection.objects.link(torso)
        material = bpy.data.materials.new('skin')
        material.diffuse_color = (0.6, 0.35, 0.25, 1)
        mesh.materials.append(material)
        uv_bake.pack_atlas(torso)
        armature = bpy.data.armatures.new('rig')
        rig = bpy.data.objects.new('rig', armature)
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        low = armature.edit_bones.new('spine')
        low.head, low.tail = (0, 0, 0), (0, 0, 0.8)
        high = armature.edit_bones.new('chest')
        high.head, high.tail, high.parent = (0, 0, 0.8), (0, 0, 1.6), low
        bpy.ops.object.mode_set(mode='OBJECT')
        for name, keep in (('spine', lambda z: z <= 0.8), ('chest', lambda z: z > 0.8)):
            torso.vertex_groups.new(name=name).add([v.index for v in mesh.vertices if keep(v.co.z)], 1.0, 'REPLACE')
        torso.modifiers.new('skin', 'ARMATURE').object = rig
        bpy.ops.wm.save_as_mainfile(filepath=str(path))

    def test_ladder_from_loose_scene_to_s5(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.build(root / 'loose.blend')
            graph = write(root / 'graph.json', GRAPH)
            brief = write(root / 'brief.json', BRIEF)
            filed = rung_host.scaffold(root / 'loose.blend', 'blob', root / 'filed.blend')
            self.assertEqual(filed['objects_filed'], 2)
            strokes = write(root / 's.json', {'schema': rung_host.STROKES_SCHEMA, 'strokes': [
                {'object': 'torso', 'kind': 'inflate', 'center': [0, -0.15, 1.2], 'radius': 0.3, 'strength': 0.03}]})
            sculpted = rung_host.sculpt_brush(root / 'filed.blend', strokes, root / 'model.blend')
            self.assertGreater(sculpted['strokes'][0]['vertices_moved'], 0)
            poses = write(root / 'poses.json', {'schema': rung_host.POSES_SCHEMA, 'poses': [
                {'name': 'bend', 'bones': {'chest': [30, 0, 0]}}]})
            for rung in rungs.RUNGS:
                entry = rung_host.submit(root / 'asset', 'blob', rung, subject_graph=graph, resolution=128, samples=1,
                                         bake_resolution=128, brief=brief if rung == 'S0' else None,
                                         blend=None if rung == 'S0' else root / 'model.blend',
                                         poses=poses if rung == 'S5' else None)
                self.assertTrue(entry['passed'], (rung, entry))
                self.assertEqual(entry['current_rung'], rung)
            last = Path(entry['evidence'])
            for name in ('geometry_report.json', 'clay_sheet.png', 'uv_audit.json', 'topology_audit.json',
                         'fit_report.json', 'bake_report.json', 'identity_bible.png', 'pose_clearance.json',
                         'model.blend'):
                self.assertTrue((last / name).is_file(), name)
            clearance = json.loads((last / 'pose_clearance.json').read_text())
            self.assertGreater(clearance['poses'][0]['max_displacement_m'], 0.05)
            self.assertEqual(len(json.loads((last / 'bake_report.json').read_text())['objects']['torso']['files']), 4)


if __name__ == '__main__':
    unittest.main()
