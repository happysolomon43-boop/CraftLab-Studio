"""Live ``vfx_engine.builders`` checks: volumes, liquid sequences and effect lights in real Blender."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

from vfx_engine import builders as B
from vfx_engine import caches as C
from vfx_engine import recipe as R
from look_engine import materials as M
from tests.rig_motion_fx import vfx_fixtures as F

BOUNDS = [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]
RES = (32, 32, 32)


def ball(radius, edge=0.0):
    """Density one inside ``radius`` of the domain centre, ``edge`` everywhere else (normalised units)."""
    axis = (np.arange(32) + 0.5) / 16 - 1
    x, y, z = np.meshgrid(axis, axis, axis, indexing='ij')
    return np.where(x * x + y * y + z * z <= radius * radius, 1.0, edge).astype(np.float32)


def luminance(pixels):
    return pixels[..., :3].mean(-1)


@unittest.skipUnless(bpy, 'needs Blender')
class Volumetric(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        F.empty_scene(bpy)

    def made(self, params, field=lambda n: ball(0.5)):
        graph = F.graph({'1': {'builder': 'volumetric', 'scale_m': 1.0, 'params': params}})
        cache = F.vdb_cache(self.out, graph, 'layer_1_volumetric', field, BOUNDS, RES)
        return graph.nodes[0], cache

    def test_grid_fills_its_domain_and_plays_the_right_file(self):
        from mathutils import Vector

        node, cache = self.made({}, lambda n: np.ones(RES))
        ref = B.build_volumetric(bpy, node, cache, frame_offset=100)
        obj, scene = ref.object(bpy), bpy.context.scene
        scene.frame_end = 200
        for frame, number in ((101, 1), (104, 4), (106, 6)):
            scene.frame_set(frame)
            grids = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.grids
            grids.load()
            self.assertEqual((grids.frame, Path(grids.frame_filepath).name), (number, f'f_{number:04d}.vdb'))
        corners = [obj.matrix_world @ Vector(c) for c in obj.evaluated_get(
            bpy.context.evaluated_depsgraph_get()).bound_box]
        np.testing.assert_allclose([min(c[i] for c in corners) for i in range(3)], BOUNDS[0], atol=1e-5)
        np.testing.assert_allclose([max(c[i] for c in corners) for i in range(3)], BOUNDS[1], atol=1e-5)
        self.assertEqual(obj['vfx_layer_id'], 1)

    def render_emitting(self, field, **params):
        node, cache = self.made({'breakup': 0, 'density': 0.05, 'emission_strength': 0.5,
                                 'emission_from': 'density', **params}, field)
        B.build_volumetric(bpy, node, cache)
        F.camera(bpy, ortho=2.0, size=100, samples=16)
        return luminance(F.render(bpy, 2))

    def test_domain_walls_are_not_visible(self):
        # A field reaching every wall at 30 % of its core: the outer 4 % must add at most 1 % of the peak.
        lum = self.render_emitting(lambda n: ball(0.5, edge=0.3))
        rows, peak = lum[45:55], lum[45:55, 45:55].mean()
        for band in (rows[:, :2], rows[:, -2:]):
            self.assertLessEqual(band.mean() / peak, 0.01)

    def test_a_saturated_box_still_has_no_hard_wall(self):
        lum = self.render_emitting(lambda n: np.ones(RES))
        rows, peak = lum[45:55], lum[45:55, 45:55].mean()
        self.assertLessEqual(rows[:, 0].mean() / peak, 0.01)        # at the wall itself
        self.assertLessEqual(rows[:, :2].mean() / peak, 0.025)      # worst case over the outer 4 %
        self.assertTrue(np.all(np.diff(rows[:, :6].mean(axis=0)) > 0), 'brightness rises smoothly inward')

    def test_hidden_outside_its_window_and_removable(self):
        node, cache = self.made({'emission_strength': 2.0, 'emission_from': 'density', 'emission_kelvin': 2400,
                                 'freq_hz': 1.0, 'speed_mps': 0.5})
        before = {bank: len(getattr(bpy.data, bank)) for bank in ('objects', 'volumes', 'materials')}
        B.build_volumetric(bpy, node, cache)
        F.camera(bpy)
        self.assertGreater(F.render(bpy, 3)[..., :3].max(), 0.05)
        self.assertEqual(F.render(bpy, 9)[..., :3].max(), 0.0)
        with self.assertRaisesRegex(ValueError, 'already built'):
            B.build_volumetric(bpy, node, cache)
        B.remove_built(bpy, node['id'])
        self.assertEqual(len(bpy.data.volumes), before['volumes'])
        self.assertEqual(len(bpy.data.materials), before['materials'])

    def test_unknown_parameters_and_foreign_caches_fail_closed(self):
        node, cache = self.made({})
        with self.assertRaisesRegex(ValueError, 'unknown parameter densty'):
            B.build_volumetric(bpy, {**node, 'params': {**node['params'], 'densty': 2}}, cache)
        with self.assertRaisesRegex(ValueError, 'no flame grid'):
            B.build_volumetric(bpy, {**node, 'params': {**node['params'], 'emission_strength': 1.0}}, cache)
        with self.assertRaisesRegex(ValueError, 'not the cache of'):
            B.build_volumetric(bpy, {**node, 'id': 'layer_2_volumetric'}, cache)
        cache.frame_path(3).write_bytes(cache.frame_path(3).read_bytes() + b'x')
        with self.assertRaises(C.CacheVerificationError):
            B.build_volumetric(bpy, node, cache)
        self.assertFalse(len(bpy.data.objects))


@unittest.skipUnless(bpy, 'needs Blender')
class Liquid(unittest.TestCase):
    def test_streams_changing_topology_from_disk(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        out = Path(temp.name)
        scene = F.empty_scene(bpy)
        graph = F.graph({'1': {'builder': 'liquid', 'scale_m': 1.0, 'params': {'foam': 0.5, 'spray_per_m2': 40}}},
                        end=4)
        node = graph.nodes[0]
        frames = {}
        for number in range(1, 4):
            obj = F.box(bpy, 'slab', (1.0, 1.0, 0.1 * number))
            if number == 3:                                  # different topology on one frame
                obj.modifiers.new('s', 'SUBSURF').levels = 1
            path = out / f'raw_{number:04d}.abc'
            C._export_frame(bpy, scene, [obj], path)
            frames[number] = path
            bpy.data.objects.remove(obj)
        cache = C.pin_frames(frames, out / 'pinned', graph=graph, node_id=node['id'], solver_kind='mantaflow',
                             blender_version=bpy.app.version_string, collider_snapshot={})
        ref = B.build_liquid(bpy, node, cache)
        self.assertEqual(len(ref.names), 3)
        counts, sprayed = [], []
        for index, obj in enumerate(ref.objects(bpy)):
            self.assertEqual(len(obj.data.vertices), 1, 'geometry stays in the external file')
            scene.frame_set(index + 1)
            visible = [o.name for o in ref.objects(bpy) if not o.hide_render]
            self.assertEqual(visible, [obj.name])
            spray = obj.modifiers['vfx_spray']
            spray.show_viewport = False
            graph_ = bpy.context.evaluated_depsgraph_get()
            counts.append(len(obj.evaluated_get(graph_).data.vertices))
            spray.show_viewport = True
            graph_ = bpy.context.evaluated_depsgraph_get()
            sprayed.append(len(obj.evaluated_get(graph_).data.vertices))
        self.assertEqual(counts[:2], [8, 8])
        self.assertGreater(counts[2], 8)
        self.assertTrue(all(more > base for more, base in zip(sprayed, counts)), (counts, sprayed))
        B.remove_built(bpy, node['id'])
        self.assertFalse(len(bpy.data.objects) or len(bpy.data.cache_files))


@unittest.skipUnless(bpy, 'needs Blender')
class InteractiveLight(unittest.TestCase):
    ROLE = {'casts_shadows': True, 'peak_kelvin_or_rgb': {'kelvin': 3000}, 'spill_radius_m': 8.0, 'exposure_ev': 1.0}

    def scene(self):
        F.empty_scene(bpy)
        F.box(bpy, 'floor', (6, 6, 0.1), (0, 0, -0.05))
        F.box(bpy, 'occluder', (0.6, 0.6, 0.05), (0.5, 0, 0.75))
        material = bpy.data.materials.new('grey')
        material.use_nodes = True
        bpy.data.objects['floor'].data.materials.append(material)
        F.camera(bpy, location=(0, 0, 5), rotation=(0, 0, 0), ortho=4.0, size=64, samples=24)

    def track(self):
        envelope = R.PhaseEnvelope.build(1, 21)
        return envelope, B.envelope_track(envelope, 1, 21, (0, 0, 1.5), 0.05)

    def test_casts_a_measurable_shadow_and_follows_the_track(self):
        self.scene()
        envelope, track = self.track()
        ref = B.build_interactive_lights(bpy, self.ROLE, track)
        light = ref.object(bpy)
        self.assertTrue(light.data.use_shadow)
        peak = envelope.bounds[1]
        lum = luminance(F.render(bpy, peak))
        # Camera looks down: 16 px per metre, centre (32, 32). The occluder's shadow falls near x = +1.
        shadow = lum[30:35, 46:51].mean()
        lit = lum[30:35, 13:18].mean()
        self.assertGreater(lit, 0.01)
        self.assertGreaterEqual((lit - shadow) / lit, 0.10)
        scene = bpy.context.scene
        for frame in (1, peak, 20):
            scene.frame_set(frame)
            self.assertAlmostEqual(light.data.energy, B.light_power(self.ROLE, track, frame), delta=1e-3)
        scene.frame_set(peak)
        self.assertAlmostEqual(light.data.energy, 200.0, delta=1e-3)

    def test_colour_comes_from_the_shared_colour_owner(self):
        from look_engine import color

        F.empty_scene(bpy)
        ref = B.build_interactive_lights(bpy, self.ROLE, self.track()[1], kind='AREA')
        np.testing.assert_allclose(ref.object(bpy).data.color, color.kelvin_to_linear_rgb(3000), atol=1e-6)


def evaluated_mesh(obj):
    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


def positions(obj):
    mesh = evaluated_mesh(obj)
    return np.array([v.co for v in mesh.vertices]).reshape(-1, 3)


def play(first, last):
    for frame in range(first, last + 1):
        bpy.context.scene.frame_set(frame)


PARTICLES = {'origin_m': [0, 0, 1.0], 'rate_per_s': 240, 'life_s': 5, 'life_jitter': 0, 'size_m': 0.02,
             'drag_per_s': 0.0}


def sim_graph(params, *, speed=2.0, end=49, **extra):
    return F.graph({'2': {'builder': 'geonodes', 'scale_m': 1.0, 'speed_mps': speed, 'params': params}},
                   end=end, **extra)


@unittest.skipUnless(bpy, 'needs Blender')
class SharedFields(unittest.TestCase):
    FIELDS = [
        {'id': 'steady', 'shape': 'uniform', 'strength_mps2': 3, 'direction': [1, 1, 0], 'radius_m': 9,
         'falloff': 1.5},
        {'id': 'front', 'shape': 'radial', 'strength_mps2': 40, 'front_speed_mps': 3, 'front_width_m': 1.5,
         'start_frame': 2},
        {'id': 'swirl', 'shape': 'vortex', 'strength_mps2': 5, 'radius_m': 5},
        {'id': 'eddies', 'shape': 'turbulence', 'strength_mps2': 4, 'scale_m': 1.3, 'freq_hz': 0.7,
         'origin_m': [0.2, 0, 0]},
    ]

    def test_node_field_matches_the_analytic_field(self):
        F.empty_scene(bpy)
        forces = [R._force(f, 0, 100) for f in self.FIELDS]
        node = {'id': 'layer_2_field', 'layer': 2, 'params': {}, 'seed_derived': 5}
        points = np.random.RandomState(1).uniform(-3, 3, (60, 3))
        mesh = bpy.data.meshes.new('probe')
        mesh.from_pydata(points.tolist(), [], [])
        obj = bpy.data.objects.new('probe', mesh)
        bpy.context.scene.collection.objects.link(obj)
        host = bpy.data.node_groups.new('host', 'GeometryNodeTree')
        for way in ('INPUT', 'OUTPUT'):
            host.interface.new_socket('Geometry', in_out=way, socket_type='NodeSocketGeometry')
        geometry = B.shader(host, 'NodeGroupInput').outputs[0]
        group = B.shader(host, 'GeometryNodeGroup')
        group.node_tree = B.force_group(bpy, node, forces, 24)
        host.links.new(B.shader(host, 'GeometryNodeInputPosition').outputs[0], group.inputs['Position'])
        host.links.new(B.shader(host, 'GeometryNodeInputSceneTime').outputs['Frame'], group.inputs['Frame'])
        moved = B.shader(host, 'GeometryNodeSetPosition',
                         {'Geometry': geometry, 'Position': group.outputs['Acceleration']})
        B.shader(host, 'NodeGroupOutput', {'Geometry': moved.outputs[0]}).is_active_output = True
        obj.modifiers.new('n', 'NODES').node_group = host
        for frame in (0, 2, 9, 30, 101):
            bpy.context.scene.frame_set(frame)
            wanted = [sum((np.array(R.field_acceleration(f, v.co, (frame - f['start_frame']) / 24))
                           for f in forces if f['start_frame'] <= frame < f['end_frame']), np.zeros(3))
                      for v in mesh.vertices]
            np.testing.assert_allclose(positions(obj), wanted, atol=1e-3)

    def test_one_field_bends_foliage_from_the_root_and_comes_off(self):
        F.empty_scene(bpy)
        stem = F.box(bpy, 'stem', (0.1, 0.1, 2.0), (0, 0, 1.0))
        rest = [v.co.copy() for v in stem.data.vertices]
        graph = sim_graph(PARTICLES, forces=[{'id': 'push', 'shape': 'uniform', 'strength_mps2': 8,
                                               'direction': [1, 0, 0]}])
        node = graph.nodes[0]
        B.bind_deformer(bpy, node, stem, graph['forces'], stiffness=16)
        bpy.context.scene.frame_set(3)
        moved = positions(stem) - np.array(rest)
        top = np.array(rest)[:, 2] > 0
        np.testing.assert_allclose(moved[top, 0], 0.5, atol=1e-5)       # 8 / 16 at the tip
        np.testing.assert_allclose(moved[~top], 0, atol=1e-6)            # the root holds
        self.assertEqual([tuple(v.co) for v in stem.data.vertices], [tuple(v) for v in rest])
        B.remove_built(bpy, node['id'])
        self.assertFalse(len(stem.modifiers) or len(bpy.data.node_groups))

    def test_solver_effectors_share_direction_and_window(self):
        scene = F.empty_scene(bpy)
        graph = sim_graph(PARTICLES, forces=[{'id': 'push', 'shape': 'uniform', 'strength_mps2': 6,
                                               'direction': [1, 0, 0], 'start_frame': 3, 'end_frame': 6}])
        ref = B.build_force_effectors(bpy, graph.nodes[0], graph['forces'])
        obj = ref.object(bpy)
        self.assertEqual(obj.field.type, 'WIND')
        scene.frame_set(4)
        np.testing.assert_allclose(obj.matrix_world.to_3x3().col[2], (1, 0, 0), atol=1e-6)
        for frame, strength in ((2, 0), (3, 6), (5, 6), (6, 0)):
            scene.frame_set(frame)
            self.assertAlmostEqual(obj.field.strength, strength, places=5)


@unittest.skipUnless(bpy, 'needs Blender')
class Simulation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        F.empty_scene(bpy, end=60)

    def built(self, graph, **kw):
        node = graph.nodes[0]
        return node, B.build_geonodes_fx(bpy, node, graph['anchors'], forces=graph.data.get('forces'), **kw)

    def test_emits_at_the_asked_rate_and_collides_without_tunnelling(self):
        floor = F.box(bpy, 'floor', (20, 20, 0.02), (0, 0, -0.01))
        graph = sim_graph(PARTICLES, anchors={'colliders': [{'object_id': 'floor', 'hash': '0' * 64}]})
        _, ref = self.built(graph)
        obj = ref.object(bpy)
        play(1, 48)
        points = positions(obj)
        self.assertEqual(len(points) // 12, 47 * 10)            # 240/s at 24 fps, 47 steps
        self.assertGreaterEqual(points[:, 2].min(), -1e-4)       # balls rest on the floor, never through it
        self.assertLess(points[:, 2].min(), 0.01)
        self.assertEqual(len(floor.modifiers), 0)

    def test_shared_field_moves_particles(self):
        params = {**PARTICLES, 'gravity_mps2': 0, 'emit_radius_m': 0, 'rate_per_s': 24}
        graph = sim_graph(params, speed=0.0, end=26, forces=[{'id': 'push', 'shape': 'uniform',
                                                              'strength_mps2': 4, 'direction': [1, 0, 0]}])
        _, ref = self.built(graph)
        play(1, 25)
        self.assertAlmostEqual(positions(ref.object(bpy))[:, 0].max(), 1.93, delta=0.08)

    def test_ribbon_follows_the_recent_socket_path(self):
        tip = bpy.data.objects.new('tip', None)
        bpy.context.scene.collection.objects.link(tip)
        for frame, x in ((1, 0.0), (24, 2.0)):
            tip.location = (x, 0, 1)
            tip.keyframe_insert('location', frame=frame)
        graph = sim_graph({'mode': 'ribbon', 'size_m': 0.05, 'trail_s': 0.5, 'gravity_mps2': 0, 'drag_per_s': 0},
                          speed=0.0, end=25, anchors={'emitter': {'object_id': 'tip'}})
        node, ref = self.built(graph)
        play(1, 24)
        points = positions(ref.object(bpy))
        self.assertAlmostEqual(points[:, 0].max(), 2.0, delta=0.01)
        self.assertAlmostEqual(points[:, 0].min(), 2.0 - 2.0 * 12 / 23, delta=0.12)     # half a second of travel
        self.assertIn('vfx_uv', evaluated_mesh(ref.object(bpy)).attributes)
        B.remove_built(bpy, node['id'])
        self.assertEqual([o.name for o in bpy.data.objects], ['tip'])
        self.assertFalse(len(bpy.data.node_groups) or len(bpy.data.materials) or len(bpy.data.meshes))

    def test_pinned_bake_is_repeatable_and_streams_back(self):
        graph = sim_graph({**PARTICLES, 'rate_per_s': 96}, end=9)
        digests = []
        for run in ('a', 'b'):
            F.empty_scene(bpy, end=20)
            node, ref = self.built(graph)
            manifest = C.bake_and_pin(bpy, graph, self.out / run, collider_snapshot={}, source=ref.object(bpy))
            digests.append([manifest['frames'][str(n)]['data_sha256'] for n in manifest.frame_numbers])
        self.assertEqual(digests[0], digests[1])
        self.assertEqual(len(set(digests[0])), len(digests[0]))              # every frame differs
        B.remove_built(bpy, node['id'])
        streamed = B.build_geonodes_fx(bpy, node, cache=manifest)
        self.assertEqual(len(streamed.names), 8)
        bpy.context.scene.frame_set(8)
        visible = [o for o in streamed.objects(bpy) if not o.hide_render]
        self.assertEqual(len(visible), 1)
        self.assertGreater(len(positions(visible[0])), 12)

    def test_missing_anchor_field_or_collider_fails_closed(self):
        for graph, message in (
                (sim_graph(PARTICLES, anchors={'emitter': {'object_id': 'nozzle'}}), 'not in the scene'),
                (sim_graph(PARTICLES, anchors={'colliders': [{'object_id': 'wall', 'hash': '0' * 64}]}),
                 'collider'),
                (sim_graph({**PARTICLES, 'forces': ['ghost']}), 'no force field named ghost'),
                (sim_graph({**PARTICLES, 'colour': '#fff'}), 'unknown parameter colour')):
            F.empty_scene(bpy)
            with self.assertRaisesRegex(ValueError, message):
                self.built(graph)


@unittest.skipUnless(bpy, 'needs Blender')
class Optical(unittest.TestCase):
    def setUp(self):
        F.empty_scene(bpy)
        self.wall = F.box(bpy, 'wall', (2, 0.1, 2))
        self.master = bpy.data.materials.new('paint')
        self.master.use_nodes = True
        surface = next(n for n in self.master.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        surface.inputs['Base Color'].default_value = (0.8, 0.8, 0.8, 1)
        surface.inputs['Roughness'].default_value = 0.9
        self.wall.data.materials.append(self.master)

    def node(self, **params):
        graph = F.graph({'7': {'builder': 'optical', 'scale_m': 1.0, 'params': params}})
        return graph.nodes[0]

    def lit_render(self, frame):
        sun = bpy.data.objects.get('sun')
        if sun is None:
            data = bpy.data.lights.new('sun', 'SUN')
            data.energy = 3.0
            sun = bpy.data.objects.new('sun', data)
            sun.rotation_euler = (0.9, 0, 0.3)
            bpy.context.scene.collection.objects.link(sun)
            F.camera(bpy, ortho=2.0, size=64, samples=16)
        return luminance(F.render(bpy, frame))

    def test_scorch_spreads_from_its_origin_and_never_edits_the_master(self):
        before = self.lit_render(6)
        node = self.node(mode='surface', color='#050505', tint_amount=1.0, radius_m=0.5, breakup=0,
                         origin_m=[0, -0.05, 0])
        B.build_optical_fx(bpy, node, ['wall'])
        start, end = self.lit_render(1), self.lit_render(6)
        centre, corner = (slice(28, 36), slice(28, 36)), (slice(2, 10), slice(2, 10))
        np.testing.assert_allclose(start[centre].mean(), before[centre].mean(), rtol=0.05)
        self.assertLess(end[centre].mean(), 0.4 * before[centre].mean())
        np.testing.assert_allclose(end[corner].mean(), before[corner].mean(), rtol=0.05)
        surface = next(n for n in self.master.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        self.assertFalse(surface.inputs['Base Color'].is_linked)
        self.assertEqual(self.wall.material_slots[0].link, 'OBJECT')
        B.remove_built(bpy, node['id'])
        self.assertEqual(self.wall.material_slots[0].material, self.master)
        self.assertEqual(self.wall.material_slots[0].link, 'DATA')
        self.assertEqual([m.name for m in bpy.data.materials], ['paint'])

    def test_dissolve_removes_the_surface(self):
        bpy.data.objects.remove(self.wall)
        mesh = bpy.data.meshes.new('sheet')                      # one layer, so holes show the background
        mesh.from_pydata([(-1, 0, -1), (1, 0, -1), (1, 0, 1), (-1, 0, 1)], [], [(0, 1, 2, 3)])
        mesh.materials.append(self.master)
        sheet = bpy.data.objects.new('sheet', mesh)
        bpy.context.scene.collection.objects.link(sheet)
        node = self.node(mode='dissolve', cells_per_m=16)
        B.build_optical_fx(bpy, node, [sheet])
        light = [float(self.lit_render(f).mean()) for f in (1, 3, 6)]
        self.assertGreater(light[0], 0.05)
        self.assertAlmostEqual(light[1] / light[0], 0.6, delta=0.08)     # frame 3 of 1..6 is 40 % dissolved
        self.assertLess(light[2] / light[0], 0.02)

    def test_rim_shell_brightens_the_silhouette_only_inside_its_window(self):
        bpy.data.objects.remove(self.wall)
        node = self.node(mode='rim', radius_m=0.7, strength=5, facing_power=3)
        refs = B.build_optical_fx(bpy, node)
        F.camera(bpy, ortho=2.0, size=64, samples=24)
        inside = luminance(F.render(bpy, 3))
        self.assertGreater(inside[32, 11], 4 * max(inside[32, 32], 1e-3))     # edge far brighter than centre
        self.assertEqual(luminance(F.render(bpy, 9)).max(), 0.0)
        self.assertFalse(refs[0].object(bpy).visible_shadow)

    def test_shimmer_leaves_beauty_alone_and_registers_its_pass(self):
        before = self.lit_render(3)
        node = self.node(mode='shimmer', offset_m=0.3, displace_px=3)
        ref, = B.build_optical_fx(bpy, node, ['wall'])
        np.testing.assert_allclose(self.lit_render(3), before, atol=0.02)
        self.assertTrue(ref.object(bpy)['optical_displace_pass'])
        self.assertIn(B.DISPLACE_AOV, bpy.context.view_layer.aovs)

    def test_targets_are_required_and_must_exist(self):
        with self.assertRaisesRegex(ValueError, 'needs at least one target'):
            B.build_optical_fx(bpy, self.node(mode='surface'))
        with self.assertRaisesRegex(ValueError, 'not in the scene'):
            B.build_optical_fx(bpy, self.node(mode='rim'), ['nothing'])


if __name__ == '__main__':
    unittest.main()


DESTROY = {'builder': 'destruction', 'scale_m': 0.6, 'speed_mps': 3.0,
           'params': {'pieces': 14, 'release_frame': 8, 'strength_pa': 2000.0}}


@unittest.skipUnless(bpy, 'needs Blender')
class Destruction(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def scene(self, *, layer=DESTROY, end=36, **params):
        F.empty_scene(bpy, end=end)
        F.box(bpy, 'floor', (8, 8, 0.2), (0, 0, -0.1))
        solid = F.box(bpy, 'solid', (0.6, 0.6, 0.6), (0, 0, 0.8))
        bpy.context.view_layer.update()
        layer = {**layer, 'params': {**layer['params'], **params}}
        graph = F.graph({'4': layer}, end=end,
                        anchors={'colliders': [{'object_id': 'floor', 'hash': 'a' * 64}]})
        return graph, graph.nodes[0], solid

    def built(self, **kw):
        graph, node, solid = self.scene(**kw)
        ref = B.build_destruction_fx(bpy, node, [solid], graph['anchors'])
        return graph, node, solid, ref

    def play(self, ref, stop=36):
        """Evaluated world positions of every fragment, stepped frame by frame."""
        track = {}
        for frame in range(1, stop):
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            track[frame] = np.array([o.evaluated_get(graph).matrix_world.translation for o in ref.objects(bpy)])
        return track

    def lowest(self, ref):
        graph = bpy.context.evaluated_depsgraph_get()
        return min((o.evaluated_get(graph).matrix_world @ v.co).z for o in ref.objects(bpy) for v in o.data.vertices)

    def test_cells_are_watertight_conserve_volume_and_show_an_interior(self):
        import bmesh

        _, node, _, ref = self.built(gap_m=0.0)
        self.assertGreaterEqual(len(ref.names), 14)
        interior = f'vfx_{node["id"]}_interior'
        cut_faces = 0
        for obj in ref.objects(bpy):
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            self.assertTrue(all(len(e.link_faces) == 2 for e in bm.edges), obj.name)
            self.assertGreater(bm.calc_volume(signed=True), 0, obj.name)
            bm.free()
            names = [m.name for m in obj.data.materials]
            cut_faces += sum(names[p.material_index] == interior for p in obj.data.polygons)
        self.assertGreater(cut_faces, len(ref.names))
        self.assertAlmostEqual(ref.extra['volume_m3'], 0.6 ** 3, delta=0.6 ** 3 * 0.005)
        self.assertGreater(ref.extra['constraints'], len(ref.names))
        self.assertTrue(ref.extra['emitters'])

    def test_solid_holds_until_release_then_shatters_onto_the_floor(self):
        _, _, solid, ref = self.built()
        track = self.play(ref)
        scene = bpy.context.scene
        scene.frame_set(7)
        self.assertFalse(solid.hide_render)
        self.assertTrue(all(o.hide_render for o in ref.objects(bpy)))
        np.testing.assert_allclose(track[1], track[6], atol=1e-4)
        start = track[7]
        spread = np.linalg.norm(track[20] - track[20].mean(0), axis=1).mean()
        self.assertGreater(spread, 1.6 * np.linalg.norm(start - start.mean(0), axis=1).mean())
        for frame in range(1, 36):
            scene.frame_set(frame)
        self.assertTrue(solid.hide_render)
        self.assertFalse(any(o.hide_render for o in ref.objects(bpy)))
        self.assertGreater(self.lowest(ref), -0.03, 'no fragment tunnels through the floor')
        self.assertLess(np.linalg.norm(track[35] - track[34], axis=1).max(), 0.15)

    def test_breaking_strength_decides_whether_the_solid_survives_a_fall(self):
        gentle = {**DESTROY, 'speed_mps': 0.0}
        def scatter_with(strength):
            _, _, _, ref = self.built(layer=gentle, strength_pa=strength)
            track = self.play(ref)
            pairs = lambda p: np.linalg.norm(p[:, None] - p[None], axis=2)
            return float(np.abs(pairs(track[35]) - pairs(track[1])).max())

        self.assertLess(scatter_with(5e8), 0.05)
        self.assertGreater(scatter_with(10.0), 0.15)

    def test_pinned_bake_repeats_streams_back_and_leaves_residue(self):
        from physics_engine import runtime  # noqa: F401  (import must not disturb the bake)

        def bake(folder):
            graph, _, _, ref = self.built()
            cache = C.bake_and_pin(bpy, graph, folder, collider_snapshot={'floor': 'a' * 64},
                                   source=ref.objects(bpy))
            return graph, ref, cache

        _, _, first = bake(self.out / 'a')
        graph, ref, second = bake(self.out / 'b')
        self.assertEqual([first['frames'][k]['data_sha256'] for k in sorted(first['frames'])],
                         [second['frames'][k]['data_sha256'] for k in sorted(second['frames'])])
        C.verify_cache(second.path)

        marks = B.rest_anchors(bpy, ref, frame=35)
        self.assertEqual(len(marks['transforms']), len(ref.names))
        self.assertTrue(marks['decals'])
        record = C.state_delta_record(second, source_shot_id='s010', end_frame=35, removed=['solid'],
                                      decals=marks['decals'])
        self.assertTrue(record['sim_residues'] and record['decals'])

        graph, node, solid = self.scene()
        cached = B.build_destruction_fx(bpy, node, [solid], graph['anchors'], cache=second)
        bpy.context.scene.frame_set(20)
        visible = [o for o in cached.objects(bpy) if not o.hide_render]
        self.assertEqual(len(visible), 1)
        evaluated = visible[0].evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
        self.assertGreater(len(evaluated.polygons), 50)
        self.assertGreater(len(evaluated.materials), 1)
        self.assertTrue(solid.hide_render)

    def test_removal_restores_the_scene_and_bad_input_is_refused(self):
        _, node, solid, _ = self.built()
        B.remove_built(bpy, node['id'])
        bpy.context.scene.frame_set(20)
        self.assertFalse(solid.hide_render)
        self.assertIsNone(bpy.context.scene.rigidbody_world)
        self.assertIsNone(bpy.data.objects['floor'].rigid_body)
        self.assertFalse([o for o in bpy.data.objects if o.name.startswith('vfx_')])

        import bmesh

        graph, node, solid = self.scene()
        bm = bmesh.new()
        bm.from_mesh(solid.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[0]], context='FACES_ONLY')
        bm.to_mesh(solid.data)
        bm.free()
        with self.assertRaisesRegex(ValueError, 'not a closed manifold'):
            B.build_destruction_fx(bpy, node, [solid], graph['anchors'])
        with self.assertRaises(ValueError):
            B.build_destruction_fx(bpy, node, [], graph['anchors'])


ON_TWOS = {'animation_rules': {'exposure_cadence': 'on-2s'}}


@unittest.skipUnless(bpy, 'needs Blender')
class NonPhotoreal(unittest.TestCase):
    def made(self, params, *, end=13, speed=0.0, style=ON_TWOS):
        F.empty_scene(bpy, end=end)
        bpy.context.scene.render.engine = 'BLENDER_EEVEE'
        graph = F.graph({'9': {'builder': 'npr', 'scale_m': 1.0, 'speed_mps': speed, 'params': params}}, end=end,
                        style='stylized_npr', style_profile=style)
        return graph, graph.nodes[0]

    def shot(self, *, size=64):
        """Render the current scene through EEVEE with a linear view."""
        scene = bpy.context.scene
        F.camera(bpy, ortho=2.4, size=size)
        scene.render.engine = 'BLENDER_EEVEE'
        scene.view_settings.view_transform = 'Standard'
        return lambda frame: F.render(bpy, frame)

    def test_bands_quantise_light_and_leave_the_master_alone(self):
        import bmesh

        _, node = self.made({'mode': 'bands', 'colors': ['#101010', '#606060', '#e0e0e0'],
                             'thresholds': [0.2, 0.55]})
        mesh = bpy.data.meshes.new('ball')
        bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=5, radius=1.0)
        bm.to_mesh(mesh)
        bm.free()
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        ball_ = bpy.data.objects.new('ball', mesh)
        bpy.context.scene.collection.objects.link(ball_)
        master = M.build_principled(bpy, 'master', '#808080')
        mesh.materials.append(master)
        sun = bpy.data.objects.new('sun', bpy.data.lights.new('sun', 'SUN'))
        sun.data.energy, sun.rotation_euler = 3.0, (np.radians(60), np.radians(35), 0)
        bpy.context.scene.collection.objects.link(sun)
        before = len(master.node_tree.nodes)

        ref = B.build_npr_fx(bpy, node, [ball_], style_profile=ON_TWOS)
        self.assertEqual(len(master.node_tree.nodes), before)
        self.assertNotEqual(ball_.material_slots[0].material, master)
        pixels = self.shot(size=96)(2)
        inside = pixels[..., 3] > 0.999 if pixels[..., 3].min() < 0.5 else luminance(pixels) > 0.001
        yy, xx = np.mgrid[0:96, 0:96]
        core = inside & ((xx - 47.5) ** 2 + (yy - 47.5) ** 2 < 34 ** 2)
        lum = luminance(pixels)[core]
        levels = np.array([((int(h, 16) / 255 + 0.055) / 1.055) ** 2.4 for h in ('10', '60', 'e0')])
        near = np.min(np.abs(lum[:, None] - levels[None]), axis=1) < 0.012
        self.assertGreater(near.mean(), 0.9, 'light falls in the three authored steps, not a gradient')
        self.assertGreaterEqual(sum(((np.abs(lum - v) < 0.012).mean() > 0.04) for v in levels), 3)

        with self.assertRaisesRegex(ValueError, 'already built'):
            B.build_npr_fx(bpy, node, [ball_])
        B.remove_built(bpy, node['id'])
        self.assertEqual(ball_.material_slots[0].material, master)

    def test_smear_trails_behind_motion_and_holds_on_twos(self):
        _, node = self.made({'mode': 'smear', 'length_s': 0.1, 'streaks': 0.0, 'min_speed_mps': 0.5})
        cube = F.box(bpy, 'cube', (0.4, 0.4, 0.4))
        for frame, x in ((0, 0.0), (4, 0.0), (5, 0.25), (12, 2.0)):
            cube.location.x = x
            cube.keyframe_insert('location', frame=frame)
        ref = B.build_npr_fx(bpy, node, [cube], style_profile=ON_TWOS)
        smear, scene = ref.object(bpy), bpy.context.scene

        def shape(frame):
            scene.frame_set(frame)
            evaluated = smear.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            xs = np.array([v.co.x for v in mesh.vertices])
            evaluated.to_mesh_clear()
            return xs, smear.hide_render, cube.matrix_world.translation.x

        self.assertTrue(shape(1)[1], 'a still object has no smear')
        xs, hidden, at = shape(7)
        self.assertFalse(hidden)
        self.assertLess(xs.min(), at - 0.2 - 0.3, 'the back is drawn out behind')
        self.assertLess(xs.max(), at + 0.2 + 1e-3, 'nothing leads the object')
        np.testing.assert_allclose(shape(7)[0], shape(8)[0], atol=1e-6)    # one drawing, two frames
        self.assertGreater(np.abs(shape(9)[0] - shape(8)[0]).max(), 0.05)
        self.assertTrue(shape(13)[1])
        self.assertTrue(all((f - 1) % 2 == 0 for f in ref.extra['smeared_frames']))

    def test_burst_draws_on_cadence_grows_and_ends(self):
        _, node = self.made({'mode': 'burst', 'strokes': 12, 'radius_m': 1.0, 'width_m': 0.03,
                             'color': '#ffffff'})
        ref = B.build_npr_fx(bpy, node, style_profile=ON_TWOS)
        layer = ref.object(bpy).data.layers[0]
        frames = [f.frame_number for f in layer.frames]
        self.assertEqual(frames, [1, 3, 5, 7, 9, 11, 13])
        reach = [max(np.linalg.norm(np.array(p.position)) for s in f.drawing.strokes for p in s.points)
                 for f in layer.frames if len(f.drawing.strokes)]
        self.assertTrue(all(b > a * 0.9 for a, b in zip(reach, reach[1:])) and reach[-1] > 2 * reach[0])
        self.assertEqual(len(layer.frames[-1].drawing.strokes), 0)
        take = self.shot(size=96)
        first, held, later, after = (luminance(take(f)) for f in (3, 4, 9, 13))
        self.assertGreater((first > 0.2).sum(), 10, 'the strokes reach the picture')
        np.testing.assert_allclose(first, held, atol=0.02)
        self.assertGreater(np.abs(later - first).max(), 0.3)
        self.assertLess(after.max(), 0.05)

    def test_bad_requests_fail_closed(self):
        _, node = self.made({'mode': 'bands'})
        bpy.context.scene.render.engine = 'CYCLES'
        cube = F.box(bpy, 'cube', (1, 1, 1))
        with self.assertRaisesRegex(ValueError, 'EEVEE'):
            B.build_npr_fx(bpy, node, [cube])
        with self.assertRaisesRegex(ValueError, 'cadence'):
            B.build_npr_fx(bpy, node, [cube], style_profile={'framerate_cadence': 'on-3s'})
        _, node = self.made({'mode': 'smear'})
        with self.assertRaises(ValueError):
            B.build_npr_fx(bpy, node, [])
