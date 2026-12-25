"""Numerical, cache, project and scene integration checks; no Blender stand-ins claimed as visual tests."""
from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from physics_engine import liquid, fracture, mesh_cache, runtime
from rigging_engine import bounds, native_armature
from reference_engine.common import read, write, digest
from roblox_adapter.adapter import story_module as town
from studio_tools import apply_simulation


def liquid_recipe():
    return {'frames':10,'fps':30,'spacing':.25,'domain':[[-1,-1,0],[1,1,2]],'fill':[[-.5,-.5,.75],[.5,.5,1.5]],'surface_resolution':24,'substeps':6}


def fracture_recipe():
    return {'size':[1,1,1],'center':[0,0,1.1],'mass':2,'frames':16,'fps':30,'break_energy':3,'fragment_energy_fraction':.08,'substeps':16}


class Liquid(unittest.TestCase):
    def test_free_fall_clock_and_particle_conservation(self):
        d=liquid_recipe();r=list(liquid.simulate(d));self.assertEqual(len(r),10);self.assertTrue(all(s['particle_count']==48 for _,s in r));self.assertLess(r[-1][1]['center'][2],r[0][1]['center'][2]);self.assertGreater(r[-1][1]['surface_volume_estimate'],0)
    def test_compression_constraint_reduces_density_and_preserves_center(self):
        d=liquid_recipe();s=liquid.prepare(d);p=s['p']*.6;before=p.mean(0);maximum=liquid.density(p,s['h']).max()
        for _ in range(6):liquid.constrain(p,s['h'],s['target'],s['spacing'])
        self.assertLess(liquid.density(p,s['h']).max(),maximum);np.testing.assert_allclose(p.mean(0),before,atol=1e-12)
    def test_zero_gravity_translation(self):
        d=liquid_recipe();d.update(gravity=[0,0,0],velocity=[.2,0,0],frames=5);r=list(liquid.simulate(d));np.testing.assert_allclose(r[-1][1]['center'],np.array(r[0][1]['center'])+[.2*4/30,0,0],atol=1e-10);np.testing.assert_allclose(r[-1][1]['mean_velocity'],[.2,0,0],atol=1e-10)
    def test_closed_oriented_surface(self):
        s=liquid.prepare(liquid_recipe());m,volume=liquid.surface(s['p'],s);mesh_cache.validate_frame(m);e=Counter(tuple(sorted((f[i],f[(i+1)%3]))) for f in m['triangles'] for i in range(3));self.assertEqual(set(e.values()),{2});tri=np.asarray(m['vertices'])[m['triangles']];self.assertAlmostEqual(float(np.einsum('ij,ij->i',tri[:,0],np.cross(tri[:,1],tri[:,2])).sum()/6),volume);self.assertGreater(volume,0)
    def test_floor_and_container_contact(self):
        d=liquid_recipe();d['frames']=25;r=list(liquid.simulate(d));self.assertGreater(r[-1][1]['wall_obstacle_projections'],0)
        for f,_ in r:
            v=np.asarray(f['vertices']);self.assertTrue(np.all(v>=np.array(d['domain'][0])-1e-6));self.assertTrue(np.all(v<=np.array(d['domain'][1])+1e-6))
    def test_sphere_obstacle(self):
        d=liquid_recipe();d['frames']=18;d['spheres']=[{'center':[0,0,.27],'radius':.23}];r=list(liquid.simulate(d));self.assertGreater(r[-1][1]['wall_obstacle_projections'],0)
        # Interpolated surface lies within one grid cell of the intended obstacle boundary.
        for f,_ in r:self.assertGreaterEqual(float(np.min(np.linalg.norm(np.asarray(f['vertices'])-[0,0,.27],axis=1))),.23-.1)
    def test_reject_underresolved_or_overlapping_input(self):
        for patch_doc in ({'surface_resolution':16,'spacing':.05},{'spheres':[{'center':[0,0,1],'radius':.5}]},{'fill':[[-2,-1,0],[1,1,1]]},{'velocity':[40,0,0],'substeps':2}):
            d={**liquid_recipe(),**patch_doc}
            with self.assertRaises(ValueError):liquid.prepare(d)
    def test_sequence_determinism_and_atomic_failure(self):
        d={**liquid_recipe(),'frames':3}
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);a=liquid.publish(d,p/'a');b=liquid.publish(d,p/'b');self.assertEqual(a,b)
            with self.assertRaises(ValueError):liquid.publish(d,p/'a')
            with self.assertRaises(ValueError):liquid.publish({**d,'spacing':.01},p/'bad')
            self.assertFalse((p/'bad').exists());self.assertFalse(any(x.name.startswith('.simulation-') for x in p.iterdir()))


class Breakup(unittest.TestCase):
    def test_impact_threshold_and_mass_energy(self):
        d=fracture_recipe();r=list(fracture.simulate(d));s=r[-1][1];self.assertEqual(len(r),d['frames']);self.assertEqual(s['break_frame'],11);self.assertAlmostEqual(s['impact_normal_energy'],11.772);self.assertEqual(s['fragment_mass_total'],2);self.assertLessEqual(s['fragment_launch_energy'],s['impact_normal_energy']);self.assertFalse(r[10][1]['broken']);self.assertTrue(r[11][1]['broken']);self.assertEqual(s['body_count'],8)
    def test_threshold_not_met_keeps_intact(self):
        d={**fracture_recipe(),'break_energy':1000};r=list(fracture.simulate(d));self.assertTrue(all(not s['broken'] and s['body_count']==1 for _,s in r));self.assertIsNone(r[-1][1]['break_frame'])
    def test_impact_outside_clock(self):
        d={**fracture_recipe(),'frames':3};r=list(fracture.simulate(d));self.assertTrue(all(not s['broken'] for _,s in r))
    def test_no_impact_zero_gravity(self):
        r=list(fracture.simulate({**fracture_recipe(),'gravity':0}));self.assertIsNone(r[-1][1]['impact_time_seconds']);self.assertFalse(r[-1][1]['broken'])
    def test_invalid_energy_allocation(self):
        with self.assertRaises(ValueError):fracture.prepare({**fracture_recipe(),'restitution':.9,'fragment_energy_fraction':.8})
    def test_break_on_final_frame(self):
        r=list(fracture.simulate({**fracture_recipe(),'frames':12}));self.assertEqual(len(r),12);self.assertTrue(r[-1][1]['broken']);self.assertEqual(r[-1][1]['break_frame'],11)


class IntegratedCache(unittest.TestCase):
    def test_native_liquid_material_and_subrange(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);d={**liquid_recipe(),'frames':6};liquid.publish(d,p/'sequence')
            with patch.object(mesh_cache,'LIB',p/'library'):
                m=mesh_cache.register('water',p/'sequence','CC0-1.0','Test','Generated test recipe');self.assertEqual(m['frame_count'],6);scene=town().anim.Scene('water',duration=.1,set_name='baseplate');scene.actor('hero','red');runtime.bind(scene,{'mesh_caches':[{'name':'water','asset':'water','start_frame':3,'transmission':.9,'ior':1.333,'smooth':True}]});b=scene.bake(30)['physics']['mesh_caches'][0];self.assertEqual(b['frame_count'],3);self.assertEqual(b['start_frame'],3);self.assertEqual(b['transmission'],.9);self.assertTrue(b['smooth']);root,manifest=mesh_cache.get('water');self.assertEqual(mesh_cache.frame_at(root,manifest,b['start_frame']),read(p/'sequence/000004.json'))
                with self.assertRaises(ValueError):mesh_cache.compile_entry({'asset':'water','start_frame':4},3,30)
                with self.assertRaises(ValueError):mesh_cache.compile_entry({'asset':'water'},3,24)
    def test_project_attach_revalidates_and_resets_review(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);liquid.publish({**liquid_recipe(),'frames':6},p/'sequence');d=p/'project';d.mkdir();write(d/'production.json',{'schema':1,'mode':'reference'});plan=d/'reference_plan.json';write(plan,{'beats':[{'start_frame':0,'end_frame':3,'place':{'hero':[0,0,0]},'review':{'visual':True,'notes':'old'}}]})
            with patch.object(mesh_cache,'LIB',p/'library'):
                mesh_cache.register('water',p/'sequence','CC0-1.0','Test','Generated test recipe');before=digest(plan)
                for bad in ({'name':'water','asset':'water','start_frame':5},{'name':'hero','asset':'water'},{'name':'water','asset':'water','transmission':1.1}):
                    with self.assertRaises(ValueError):apply_simulation(d,0,bad)
                    self.assertEqual(digest(plan),before)
                result=apply_simulation(d,0,{'name':'water','asset':'water','start_frame':2});self.assertEqual(result['frame_count'],3);self.assertFalse(read(plan)['beats'][0]['review']['visual']);self.assertFalse((d/'.production_lock'/'owner.json').exists());new=digest(plan)
                with self.assertRaises(ValueError):apply_simulation(d,0,{'name':'water','asset':'water'})
                self.assertEqual(digest(plan),new)
    def test_material_validation(self):
        for fields in ({'ior':.99},{'smooth':1},{'transmission':True},{'start_frame':True},{'start_frame':-1}):
            with self.assertRaises(ValueError):runtime.validate({'mesh_caches':[{'name':'water','asset':'water',**fields}]},1)
    def test_cache_name_conflicts_with_actor(self):
        s=town().anim.Scene('cache_conflict',duration=.1,set_name='baseplate');s.actor('hero','red');runtime.bind(s,{'mesh_caches':[{'name':'hero','asset':'water'}]})
        with self.assertRaisesRegex(ValueError,'name collides'):s.bake(30)
    def test_hash_tampering_blocks_bake(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);fracture.publish({**fracture_recipe(),'frames':3},p/'sequence')
            with patch.object(mesh_cache,'LIB',p/'library'):
                mesh_cache.register('block',p/'sequence','CC0-1.0','Test','Generated test recipe');(p/'library/block/000002.json').write_text('{}')
                with self.assertRaises(ValueError):mesh_cache.compile_entry({'asset':'block'},3,30)


class Grounding(unittest.TestCase):
    def report(self):
        return {'schema':'articulated-bounds/v1','asset':'rig','files':{'model.blend':'a','action.json':'b'},'fps':2,'samples':[{'time':0,'min':[-1,-1,-2],'max':[1,1,2],'head':[0,0,1]},{'time':.5,'min':[-1,-1,-1],'max':[1,1,3],'head':[0,0,2]},{'time':1,'min':[-1,-1,-2],'max':[1,1,2],'head':[0,0,1]}]}
    def test_lowest_interpolation(self):
        self.assertAlmostEqual(bounds.lowest(self.report()['samples'],.25),-1.5)
    def test_scaled_grounding_native_bake(self):
        r=self.report();s=town().anim.Scene('ground',duration=1,set_name='baseplate');a=s.actor('hero','red');action={'frames':[{'time':0},{'time':1}]}
        with patch.object(native_armature,'get',return_value=(None,{'files':r['files']},action)):
            native_armature.bind(s,{'hero':{'asset':'rig','bounds':r,'scale':2,'ground_mesh':True}});b=s.bake(30);self.assertEqual(b['articulated']['hero']['grounding'],'sampled_mesh_minimum');self.assertAlmostEqual(b['frames'][0]['actors']['hero']['loc'][2],4);self.assertAlmostEqual(b['frames'][15]['actors']['hero']['loc'][2],2);self.assertAlmostEqual(a.bounds(.5)['min'][2],0)
    def test_airborne_root_channel_preserved(self):
        r=self.report();s=town().anim.Scene('ground',duration=1,set_name='baseplate');a=s.actor('hero','red');a.key(0,{'root.ground':0,'root.z':7})
        with patch.object(native_armature,'get',return_value=(None,{'files':r['files']},{'frames':[{'time':0},{'time':1}]})):
            native_armature.bind(s,{'hero':{'asset':'rig','bounds':r,'ground_mesh':True}});self.assertAlmostEqual(s.bake(30)['frames'][0]['actors']['hero']['loc'][2],7)

    def test_grounding_without_bounds_rejected(self):
        s=town().anim.Scene('ground',duration=1,set_name='baseplate');s.actor('hero','red');r=self.report()
        with patch.object(native_armature,'get',return_value=(None,{'files':r['files']},{'frames':[{'time':0},{'time':1}]})):
            with self.assertRaises(ValueError):native_armature.bind(s,{'hero':{'asset':'rig','ground_mesh':True}})


_ADAPTER_SNAP = None


def setUpModule():
    global _ADAPTER_SNAP
    from production_engine.inventory import ADAPTER_REGISTRY
    from roblox_adapter import register_adapter
    _ADAPTER_SNAP = ADAPTER_REGISTRY.snapshot()
    register_adapter(ADAPTER_REGISTRY)


def tearDownModule():
    if _ADAPTER_SNAP is not None:
        from production_engine.inventory import ADAPTER_REGISTRY
        ADAPTER_REGISTRY.restore(_ADAPTER_SNAP)

if __name__=='__main__':unittest.main()
