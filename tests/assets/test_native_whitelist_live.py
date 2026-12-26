"""Publish-and-load round trips in a real Blender (`bpy`). Skipped without it."""
import copy, os, tempfile, unittest
from pathlib import Path

try:
    import bpy
except ImportError:
    bpy=None

from reference_engine.common import read, write, digest
from visual_asset_engine.construction import native_publication as N, publication as P, surface_cache
from visual_asset_engine.interoperability.coordinates import CANONICAL

AUDIT={'content':{},'rigs':{}}


def clock(animated_frames=None):
    if animated_frames is None:
        return {'mode':'diagnostic','local':{'start':1,'end':2,'fps':24},'production_interval':None}
    n=animated_frames
    return {'mode':'production','local':{'start':1,'end':1+n,'fps':24},'production_interval':[10,10+n],'frame_offset':9}


@unittest.skipUnless(bpy,'needs the bpy module or a Blender Python')
class LivePublication(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene=bpy.context.scene;self.scene.render.fps=24

    # --- scene helpers ---------------------------------------------------
    def collection(self):
        coll=bpy.data.collections.new(P.COLLECTION);self.scene.collection.children.link(coll);return coll

    def add(self,coll,name,data):
        o=bpy.data.objects.new(name,data);coll.objects.link(o);o['studio_component_id']=name;return o

    def material(self,name='paint'):
        m=bpy.data.materials.new(name);m.use_nodes=True;return m

    def cube(self,coll,name,size=1.0,at=(0,0,0),material=None):
        s=size/2
        v=[(x,y,z) for x in (-s,s) for y in (-s,s) for z in (-s,s)]
        f=[(0,1,3,2),(4,6,7,5),(0,4,5,1),(2,3,7,6),(0,2,6,4),(1,5,7,3)]
        me=bpy.data.meshes.new(name);me.from_pydata(v,[],f);me.materials.append(material or self.material(name+'_mat'))
        o=self.add(coll,name,me);o.location=at;return o

    def publish(self,coll,kind='prop',frames=None,name='out'):
        out=self.root/name;out.mkdir()
        bpy.context.view_layer.update()
        receipt=N.package(bpy,coll,out,kind=kind,coords=copy.deepcopy(CANONICAL),head=None,audit=AUDIT,
                          timing_for=lambda animated:P.clock_info(clock(frames),animated),source_sha='1'*64)
        return out,receipt

    def load(self,out,receipt,start=30,count=None):
        """Load into an empty film scene; load() replays every frame against the receipt."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene=bpy.context.scene;scene.render.fps=24
        if receipt['timing']['animated']:
            scene['studio_production_frame_start']=receipt['timing']['interval'][0]
            scene['studio_production_frame_count']=count or receipt['timing']['end']-receipt['timing']['start']
        write(out/'manifest.json',{'asset':'live'})
        m={'asset':'live','files':{'native_receipt.json':digest(out/'native_receipt.json')}}
        return N.load(bpy,out,m,receipt,'instance_1')

    # --- static, every non-mesh kind -------------------------------------
    def test_static_prop_with_every_geometry_kind(self):
        coll=self.collection()
        body=self.cube(coll,'body')
        cutter=self.cube(coll,'cutter',0.5,at=(0.5,0,0))
        mod=body.modifiers.new('cut','BOOLEAN');mod.object=cutter
        wrap=body.modifiers.new('wrap','SHRINKWRAP');wrap.target=cutter;wrap.offset=0.01;wrap.show_viewport=False;wrap.show_render=False

        smoke=self.material('smoke');nt=smoke.node_tree
        nt.nodes.remove(nt.nodes['Principled BSDF'])
        vol=nt.nodes.new('ShaderNodeVolumePrincipled')
        nt.links.new(vol.outputs['Volume'],nt.nodes['Material Output'].inputs['Volume'])
        v=bpy.data.volumes.new('fog');v.materials.append(smoke);fog=self.add(coll,'fog',v)
        conv=fog.modifiers.new('fill','MESH_TO_VOLUME');conv.object=cutter;conv.voxel_amount=16

        dots=bpy.data.pointclouds.new('dots');dots.resize(4)
        for i,x in enumerate(dots.attributes['position'].data):x.vector=(i*0.2,1,0)
        dots.materials.append(self.material('dot'));self.add(coll,'dots',dots)

        hair=bpy.data.hair_curves.new('hair');hair.add_curves([3,3])
        for i,x in enumerate(hair.attributes['position'].data):x.vector=(i%3*0.1,-1,i//3*0.3+i%3*0.2)
        hm=self.material('hairmat');t=hm.node_tree;t.nodes.remove(t.nodes['Principled BSDF'])
        bsdf=t.nodes.new('ShaderNodeBsdfHairPrincipled');t.links.new(bsdf.outputs[0],t.nodes['Material Output'].inputs['Surface'])
        hair.materials.append(hm);self.add(coll,'hair',hair)

        gp=bpy.data.grease_pencils.new('ink');drawing=gp.layers.new('line').frames.new(1).drawing;drawing.add_strokes([3])
        for i,p in enumerate(drawing.strokes[0].points):p.position=(i*0.3,0,1.5);p.radius=0.02
        gm=bpy.data.materials.new('inkmat');bpy.data.materials.create_gpencil_data(gm);gp.materials.append(gm);self.add(coll,'ink',gp)

        for n in (1001,1002):
            im=bpy.data.images.new('t%d'%n,8,8);im.filepath_raw=str(self.root/('tile.%d.png'%n));im.file_format='PNG';im.save()
        tex=bpy.data.images.load(str(self.root/'tile.1001.png'));tex.source='TILED';tex.filepath=str(self.root/'tile.<UDIM>.png')
        tex.tiles.new(1002);tex.reload();tex.pack()
        skin=self.material('udim');node=skin.node_tree.nodes.new('ShaderNodeTexImage');node.image=tex
        skin.node_tree.links.new(node.outputs['Color'],skin.node_tree.nodes['Principled BSDF'].inputs['Base Color'])
        self.cube(coll,'card',0.4,at=(-1,0,0),material=skin)

        out,r=self.publish(coll)
        self.assertEqual({r['components'][n] for n in ('fog','dots','hair','ink')},{'VOLUME','POINTCLOUD','CURVES','GREASEPENCIL'})
        self.assertFalse(r['timing']['animated'])
        row=r['frames'][0]
        self.assertEqual(set(row['nonmesh']),{'fog','dots','hair','ink'})
        self.assertEqual(row['nonmesh']['hair']['count'],2)
        cached=surface_cache.load(out)
        self.assertEqual(set(cached['frames'][0]['components']),{'body','cutter','card'})
        root,objects,info=self.load(out,r)
        self.assertEqual(info['component_count'],7)

    # --- time: node groups, NLA, drivers, Alembic, all remapped -----------
    def alembic(self):
        o=self.cube(self.scene.collection,'src')
        for f,z in ((1,1.0),(8,2.5)):
            for vert in o.data.vertices:
                vert.co.z=abs(vert.co.z)*(z if vert.co.z>0 else -1);vert.keyframe_insert('co',frame=f)
        path=str(self.root/'wave.abc')
        self.assertEqual(bpy.ops.wm.alembic_export(filepath=path,start=1,end=8,as_background_job=False),{'FINISHED'})
        bpy.ops.wm.read_factory_settings(use_empty=True);self.scene=bpy.context.scene;self.scene.render.fps=24
        return path

    def test_animated_subject_remaps_every_time_source(self):
        abc=self.alembic()
        coll=self.collection()
        # 1. Geometry nodes with a keyed modifier input.
        grown=self.cube(coll,'grown')
        tree=bpy.data.node_groups.new('lift','GeometryNodeTree')
        tree.interface.new_socket('Geometry',in_out='INPUT',socket_type='NodeSocketGeometry')
        tree.interface.new_socket('Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
        height=tree.interface.new_socket('Height',in_out='INPUT',socket_type='NodeSocketFloat')
        gi=tree.nodes.new('NodeGroupInput');go=tree.nodes.new('NodeGroupOutput')
        move=tree.nodes.new('GeometryNodeSetPosition');vec=tree.nodes.new('ShaderNodeCombineXYZ')
        tree.links.new(gi.outputs['Geometry'],move.inputs['Geometry']);tree.links.new(gi.outputs['Height'],vec.inputs['Z'])
        tree.links.new(vec.outputs[0],move.inputs['Offset']);tree.links.new(move.outputs[0],go.inputs['Geometry'])
        mod=grown.modifiers.new('lift','NODES');mod.node_group=tree
        socket=getattr(mod.properties.inputs,height.identifier)
        for f,value in ((1,0.0),(6,1.0)):socket.value=value;socket.keyframe_insert('value',frame=f)
        # 2. An NLA strip.
        pivot=self.cube(coll,'pivot',0.2,at=(2,0,0))
        for f,y in ((1,0.0),(6,1.0)):pivot.location.y=y;pivot.keyframe_insert('location',index=1,frame=f)
        action=pivot.animation_data.action;pivot.animation_data.action=None
        pivot.animation_data.nla_tracks.new().strips.new('slide',1,action)
        # 3. A math-only driver reading another component.
        follower=self.cube(coll,'follower',0.2,at=(3,0,0))
        curve=follower.driver_add('location',2);var=curve.driver.variables.new();var.name='y';var.type='TRANSFORMS'
        var.targets[0].id=pivot;var.targets[0].transform_type='LOC_Y';curve.driver.expression='y*2+0.5'
        # 4. An Alembic mesh sequence cache.
        waved=self.cube(coll,'waved',at=(-3,0,0))
        self.assertEqual(bpy.ops.cachefile.open(filepath=abc),{'FINISHED'})
        cache=bpy.data.cache_files[0]
        reader=waved.modifiers.new('cache','MESH_SEQUENCE_CACHE');reader.cache_file=cache
        bpy.context.view_layer.update()
        reader.object_path=next(p.path for p in cache.object_paths if p.path.lower().endswith('mesh') or p.path.count('/')>=2)

        out,r=self.publish(coll,frames=8)
        self.assertTrue(r['timing']['animated'])
        self.assertIn('native_authored_motion',r['capabilities'])
        self.assertEqual(len(r['caches']),1)
        self.assertTrue((out/next(iter(r['caches']))).is_file())
        self.assertGreater(len({row['surface_sha256'] for row in r['frames']}),1)
        # Every source must actually move, or the remap check below proves nothing.
        frames=surface_cache.load(out)['frames']
        for name in ('grown','pivot','follower','waved'):
            self.assertNotEqual(frames[0]['components'][name],frames[4]['components'][name],name)
        # The consuming beat starts two frames into the authored interval.
        _,_,info=self.load(out,r,count=6)
        self.assertEqual(info['evaluated_frames'],6)

    # --- world master ----------------------------------------------------
    def test_world_master_instances_and_object_materials(self):
        coll=self.collection()
        stock=bpy.data.collections.new('stock')
        post=self.cube(stock,'post',0.2,at=(0,0,0.1))
        for i,x in enumerate((-2.0,0.0,2.0)):
            e=self.add(coll,'row%d'%i,None);e.instance_type='COLLECTION';e.instance_collection=stock;e.location=(x,0,0)
        shared=self.cube(coll,'wall_a',at=(0,3,0))
        twin=self.add(coll,'wall_b',shared.data);twin.location=(0,-3,0)
        slot=twin.material_slots[0];slot.link='OBJECT';slot.material=self.material('override')
        out,r=self.publish(coll,kind='world_master')
        self.assertEqual(r['components']['post'],'PROTOTYPE')
        self.assertEqual(r['components']['row0'],'INSTANCER')
        surfaces=surface_cache.load(out)['frames'][0]['components']
        self.assertNotIn('post',surfaces)
        self.assertEqual(len(surfaces['row1']['vertices']),8)
        self.assertAlmostEqual(r['size'][0],4.2,places=4)
        _,objects,_=self.load(out,r)
        self.assertNotIn('post',{o['studio_native_component_id'] for o in objects})

    def test_instancing_outside_a_world_master_is_refused(self):
        coll=self.collection();stock=bpy.data.collections.new('stock');self.cube(stock,'post',0.2)
        e=self.add(coll,'row',None);e.instance_type='COLLECTION';e.instance_collection=stock
        with self.assertRaisesRegex(ValueError,'world master'):self.publish(coll)

    # --- fail closed -----------------------------------------------------
    def node_modifier(self,o,build):
        tree=bpy.data.node_groups.new('g','GeometryNodeTree')
        tree.interface.new_socket('Geometry',in_out='INPUT',socket_type='NodeSocketGeometry')
        tree.interface.new_socket('Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
        build(tree,tree.nodes.new('NodeGroupInput'),tree.nodes.new('NodeGroupOutput'))
        o.modifiers.new('g','NODES').node_group=tree

    def test_scene_time_node_is_refused(self):
        coll=self.collection();o=self.cube(coll,'body')
        def build(tree,gi,go):
            tree.nodes.new('GeometryNodeInputSceneTime');tree.links.new(gi.outputs[0],go.inputs[0])
        self.node_modifier(o,build)
        with self.assertRaisesRegex(ValueError,'replayed deterministically'):self.publish(coll)

    def test_unrealized_instances_are_refused(self):
        coll=self.collection();o=self.cube(coll,'body')
        def build(tree,gi,go):
            inst=tree.nodes.new('GeometryNodeInstanceOnPoints');ball=tree.nodes.new('GeometryNodeMeshCube')
            tree.links.new(gi.outputs[0],inst.inputs['Points']);tree.links.new(ball.outputs[0],inst.inputs['Instance'])
            tree.links.new(inst.outputs[0],go.inputs[0])
        self.node_modifier(o,build)
        with self.assertRaisesRegex(ValueError,'Realize'):self.publish(coll)

    def test_live_simulation_and_external_driver_are_refused(self):
        coll=self.collection();o=self.cube(coll,'body');o.modifiers.new('c','CLOTH')
        with self.assertRaisesRegex(ValueError,'Alembic'):self.publish(coll,name='a')
        o.modifiers.clear()
        outside=bpy.data.objects.new('outside',None);self.scene.collection.objects.link(outside)
        curve=o.driver_add('location',0);var=curve.driver.variables.new();var.type='TRANSFORMS'
        var.targets[0].id=outside;curve.driver.expression='var'
        with self.assertRaisesRegex(ValueError,'outside the subject'):self.publish(coll,name='b')


if __name__=='__main__':
    unittest.main()
