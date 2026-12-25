"""Actual native foundation, topology reconstruction, skinning and cloth replay tests.
No simulated Blender evidence. Private Starter case runs only with installed source.
"""
import math, subprocess, tempfile, unittest
from pathlib import Path
from reference_engine.common import ROOT,read,digest
from visual_asset_engine.modeling.native_host import foundation_native
from rigging_engine.native_armature import validate_action
from director_engine.creative.contracts import token


class NativeFoundationRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import settings
        cls.exe=settings.blender_exe(required=False)
        if not cls.exe:raise unittest.SkipTest('Blender unavailable; native foundation runtime remains unverified')
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup);cls.root=Path(cls.tmp.name)
        subprocess.run([cls.exe,'--background','--factory-startup','--disable-autoexec','-t','2','--python-exit-code','1','--python',str(Path(__file__).with_name('native_foundation_fixture.py')),'--',str(cls.root)],check=True,timeout=60,capture_output=True)
    def inspect(self,source,name,starter=None):
        p=self.root/(name+'.json');foundation_native('inspect',source,p,starter=starter);return read(p)
    def execute(self,action,source,spec,name,starter=None):
        out=self.root/(name+'.blend');r=foundation_native(action,source,out,starter=starter,edits=spec);report=read(r['receipt']);self.assertEqual(report['output_sha256'],digest(out));self.assertTrue(report['reopened']);self.assertFalse(report['production_approved']);self.assertEqual(len(report['blender_binary_sha256']),64);return out,report
    def test_quadri_and_voxel_preserve_skin_uv_shape_and_pose(self):
        source=self.root/'rig_source.blend';inspection=self.inspect(source,'rig');mesh=inspection['meshes']['Body']
        for method,options in [('quadriflow',{'target_faces':500}),('voxel',{'voxel_size':.075})]:
            with self.subTest(method=method):
                spec={'schema':'studio-native-retopology/v1','source_sha256':inspection['source_sha256'],'mesh':'Body','geometry_sha256':mesh['geometry_sha256'],'method':method,'maximum_distance':.12,'pose_frames':[1,12],'maximum_pose_distance':.16,**options}
                _,receipt=self.execute('retopo',source,spec,'retopo_'+method);r=receipt['meshes']['Body'];self.assertEqual(r['method'],method);self.assertEqual(r['deform_bones'],['root','upper']);self.assertEqual(r['uv_layers'],['UVMap']);self.assertEqual(r['shape_keys'],['Basis','Breath']);self.assertEqual(set(r['pose_sampled_distances']),{'1','12'});self.assertLessEqual(max(r['pose_sampled_distances'].values()),.16);self.assertEqual(digest(source),inspection['source_sha256'])
                if method=='quadriflow':self.assertEqual(r['quads'],r['target_polygons'])
    def test_arbitrary_authored_skeleton_and_exported_action(self):
        source=self.root/'unbound.blend';i=self.inspect(source,'unbound');g=i['meshes']['Body'];bones=[{'name':'root','parent':None,'head':[0,0,-1.2],'tail':[0,0,0]},{'name':'upper','parent':'root','head':[0,0,0],'tail':[0,0,1.2]}];identity=[1,0,0,0];q=[math.cos(.175),0,math.sin(.175),0];poses=[{'frame':1,'rotations':{'root':identity,'upper':identity}},{'frame':12,'rotations':{'root':identity,'upper':q}}]
        for method in ('heat','explicit'):
            spec={'schema':'studio-native-rebind/v1','source_sha256':i['source_sha256'],'mesh':'Body','geometry_sha256':g['geometry_sha256'],'bones':bones,'weight_method':method,'poses':poses}
            if method=='explicit':
                spec['weights']=[]
                for v in g['geometry']['vertices']:
                    w=max(0,min(1,(v[2]+.4)/.8));spec['weights'].append({k:x for k,x in [('root',1-w),('upper',w)] if x>0})
            out,r=self.execute('rebind',source,spec,'bound_'+method);result=r['meshes']['Body'];action=validate_action(read(out.with_suffix('.action.json')));self.assertEqual(token(action),result['action_sha256']);self.assertEqual(result['bones'],2);self.assertGreater(result['maximum_pose_displacement'],.01);self.assertEqual(result['weight_method'],method)
    def test_reconstructed_rig_registered_native_consumer(self):
        from unittest.mock import patch
        from rigging_engine import native_armature as A
        source=self.root/'unbound.blend';i=self.inspect(source,'adoption_source');g=i['meshes']['Body']
        bones=[{'name':'root','parent':None,'head':[0,0,-1.2],'tail':[0,0,0]},{'name':'upper','parent':'root','head':[0,0,0],'tail':[0,0,1.2]}]
        identity=[1,0,0,0];q=[math.cos(.175),0,math.sin(.175),0]
        spec={'schema':'studio-native-rebind/v1','source_sha256':i['source_sha256'],'mesh':'Body','geometry_sha256':g['geometry_sha256'],'bones':bones,'weight_method':'heat','poses':[{'frame':1,'rotations':{'root':identity,'upper':identity}},{'frame':12,'rotations':{'root':identity,'upper':q}}]}
        out,receipt=self.execute('rebind',source,spec,'adopt_bound');result=receipt['meshes']['Body'];registry=self.root/'adopt_registry'
        with patch.object(A,'LIB',registry):
            m=A.register('fixture_reconstructed_v1',out,out.with_suffix('.action.json'),result['collection'],result['armature'],'CC0','Studio fixture',str(source));A.get('fixture_reconstructed_v1')
        script=self.root/'adopt_worker.py'
        script.write_text('import bpy,sys\nfrom pathlib import Path\nsys.path.insert(0,'+repr(str(ROOT))+')\nfrom rigging_engine import native_armature as A\nA.LIB=Path('+repr(str(registry))+')\nbpy.ops.wm.read_factory_settings(use_empty=True)\nscene=bpy.context.scene;scene.render.fps=24\nproxy=bpy.data.objects.new("proxy",None);scene.collection.objects.link(proxy)\ncoll=bpy.data.collections.new("proxy_parts");scene.collection.children.link(coll)\n_,m,doc=A.get("fixture_reconstructed_v1")\nreport={}\nupdate=A.install(bpy,scene,{"hero":{"root":proxy,"collection":coll}},{"articulated":{"hero":{"asset":m["id"],"files":m["files"],"scale":1}},"fps":24},report)\nupdate({"actors":{"hero":{"vis":True}}})\nmesh=next(o for o in scene.objects if o.type=="MESH" and o.get("studio_articulated_instance")=="hero")\ndef positions(frame):\n scene.frame_set(round(frame));bpy.context.view_layer.update();return [v.co.copy() for v in mesh.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices]\na=positions(1);b=positions(1+doc["frames"][-1]["time"]*24)\nassert max((x-y).length for x,y in zip(a,b))>.01\nassert report["articulated_loaded"]["hero"]["files"]==m["files"]\n',encoding='utf8')
        run=subprocess.run([self.exe,'--background','--factory-startup','--disable-autoexec','-t','2','--python-exit-code','1','--python',str(script)],capture_output=True,timeout=90)
        self.assertEqual(run.returncode,0,(run.stdout+run.stderr).decode(errors='replace')[-8000:])
    def test_multi_mesh_wardrobe_rig_exact_receipt_and_adoption(self):
        from unittest.mock import patch
        from copy import deepcopy
        from rigging_engine import native_armature as A
        from rigging_engine.native_rebind import validate
        from reference_engine.common import write
        source=self.root/'assembly_source.blend';i=self.inspect(source,'assembly');g=i['meshes'];bones=[{'name':'root','parent':None,'head':[0,0,-1.2],'tail':[0,0,0]},{'name':'upper','parent':'root','head':[0,0,0],'tail':[0,0,1.2]}]
        q=[math.cos(.175),0,math.sin(.175),0];identity=[1,0,0,0]
        weights=[]
        for v in g['Garment']['geometry']['vertices']:
            w=max(0,min(1,(v[2]+.4)/.8));weights.append({k:x for k,x in [('root',1-w),('upper',w)] if x>0})
        spec={'schema':'studio-native-rebind/v1','source_sha256':i['source_sha256'],'mesh':'Body','geometry_sha256':g['Body']['geometry_sha256'],'bones':bones,'weight_method':'heat','poses':[{'frame':1,'rotations':{'root':identity,'upper':identity}},{'frame':12,'rotations':{'root':identity,'upper':q}}], 'parts':[{'mesh':'Garment','geometry_sha256':g['Garment']['geometry_sha256'],'weight_method':'explicit','weights':weights},{'mesh':'Badge','geometry_sha256':g['Badge']['geometry_sha256'],'weight_method':'rigid','bone':'upper'}]}
        bad=deepcopy(spec);bad['parts'][1]['bone']='unknown';self.assertRaises(ValueError,validate,bad)
        bad=deepcopy(spec);bad['parts'][1]['mesh']='Body';self.assertRaises(ValueError,validate,bad)
        out,receipt=self.execute('rebind',source,spec,'assembly_bound');row=receipt['meshes']['Body'];self.assertEqual(set(row['parts']),{'Body','Garment','Badge'});self.assertTrue(all(v['maximum_pose_displacement']>.01 for v in row['parts'].values()));self.assertEqual(row['action']['shape_tracks'][0]['object'],'Garment')
        receipt_path=out.with_suffix('.receipt.json');action=out.with_suffix('.action.json');registry=self.root/'assembly_registry'
        with patch.object(A,'LIB',registry):
            bad=deepcopy(receipt);bad['output_sha256']='0'*64;bad_path=self.root/'wrong_receipt.json';write(bad_path,bad)
            args=(out,action,row['collection'],row['armature'],'CC0','Studio fixture',str(source))
            with self.assertRaisesRegex(ValueError,'exact reopened'):A.register('invalid',*args,rebind_receipt=bad_path)
            self.assertFalse((registry/'invalid').exists())
            m=A.register('assembly_v1',*args,rebind_receipt=receipt_path);self.assertIn('rebind_receipt.json',m['files']);A.get('assembly_v1')
            from types import SimpleNamespace
            actor=SimpleNamespace(name='hero');scene=SimpleNamespace(actors=[actor],duration=.5,production_fps=24)
            with patch('rigging_engine.contact_craft.configure'):A.bind(scene,{'hero':{'asset':'assembly_v1'}})
            scene.duration=.6
            with self.assertRaisesRegex(ValueError,'Action must cover'):A.bind(scene,{'hero':{'asset':'assembly_v1'}})
        script=self.root/'assembly_adopt.py'
        script.write_text('import bpy,sys,math\nfrom pathlib import Path\nsys.path.insert(0,'+repr(str(ROOT))+')\nfrom rigging_engine import native_armature as A\nA.LIB=Path('+repr(str(registry))+')\nbpy.ops.wm.read_factory_settings(use_empty=True)\nscene=bpy.context.scene;scene.render.fps=24\nproxy=bpy.data.objects.new("proxy",None);scene.collection.objects.link(proxy)\ncoll=bpy.data.collections.new("proxy_parts");scene.collection.children.link(coll)\n_,m,doc=A.get("assembly_v1")\nreport={}\nupdate=A.install(bpy,scene,{"hero":{"root":proxy,"collection":coll}},{"articulated":{"hero":{"asset":m["id"],"files":m["files"],"scale":1}},"fps":24},report)\nupdate({"actors":{"hero":{"vis":True}}})\nmeshes={o["studio_rebind_part"]:o for o in scene.objects if o.type=="MESH" and o.get("studio_articulated_instance")=="hero"}\nassert set(meshes)=={"Body","Garment","Badge"}\ndef points(frame):\n scene.frame_set(frame);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();return {n:[o.matrix_world@v.co for v in o.evaluated_get(dg).data.vertices] for n,o in meshes.items()}\na=points(1);b=points(1+round(doc["frames"][-1]["time"]*24))\nassert all(max((x-y).length for x,y in zip(a[n],b[n]))>.01 for n in meshes)\nassert abs(meshes["Garment"].data.shape_keys.key_blocks["Fit"].value-.3)<1e-5\nassert report["articulated_loaded"]["hero"]["measured"]["rebind_receipt_sha256"]==m["files"]["rebind_receipt.json"]\n',encoding='utf8')
        run=subprocess.run([self.exe,'--background','--factory-startup','--disable-autoexec','-t','2','--python-exit-code','1','--python',str(script)],capture_output=True,timeout=90)
        self.assertEqual(run.returncode,0,(run.stdout+run.stderr).decode(errors='replace')[-8000:])
    def test_native_wardrobe_cache_registered_actor(self):
        from unittest.mock import patch
        from rigging_engine import native_armature as A
        from director_engine.creative import requirements
        from types import SimpleNamespace
        source=self.root/'assembly_source.blend';i=self.inspect(source,'cache_assembly');g=i['meshes'];bones=[{'name':'root','parent':None,'head':[0,0,-1.2],'tail':[0,0,0]},{'name':'upper','parent':'root','head':[0,0,0],'tail':[0,0,1.2]}]
        q=[math.cos(.125),0,math.sin(.125),0];identity=[1,0,0,0];weights=[]
        for v in g['Garment']['geometry']['vertices']:
            w=max(0,min(1,(v[2]+.4)/.8));weights.append({k:x for k,x in [('root',1-w),('upper',w)] if x>0})
        spec={'schema':'studio-native-rebind/v1','source_sha256':i['source_sha256'],'mesh':'Body','geometry_sha256':g['Body']['geometry_sha256'],'bones':bones,'weight_method':'heat','poses':[{'frame':1,'rotations':{'root':identity,'upper':identity}},{'frame':12,'rotations':{'root':identity,'upper':q}}], 'parts':[{'mesh':'Garment','geometry_sha256':g['Garment']['geometry_sha256'],'weight_method':'explicit','weights':weights},{'mesh':'Badge','geometry_sha256':g['Badge']['geometry_sha256'],'weight_method':'rigid','bone':'upper'}]}
        bound,receipt=self.execute('rebind',source,spec,'cache_actor_source');registry=self.root/'cache_registry'
        for mode,extra in [('corrective',{}),('cloth',{'quality':8,'pin_group':'upper'})]:
            with self.subTest(mode=mode):
                recipe={'schema':'studio-native-garment-bake/v1','source_sha256':digest(bound),'garment':'Garment','colliders':['Body'],'mode':mode,'first':1,'last':12,'clearance':.005,'maximum_correction':.3,'actor':{'rebind_receipt':receipt},**extra}
                out,report=self.execute('garment-bake',bound,recipe,'actor_cache_'+mode);result=next(iter(report['meshes'].values()));row=result['rig_adoption'];cache=row['cache']
                self.assertEqual(len(cache['local_geometry_sha256']),12);self.assertTrue(out.with_suffix('.action.json').is_file())
                if mode=='cloth':self.assertGreater(result['native_simulation_displacement'],1e-6);self.assertEqual(len(result['unsimulated_geometry_sha256']),12)
                else:self.assertEqual(result['native_simulation_displacement'],0)
                asset='actor_cache_'+mode
                with patch.object(A,'LIB',registry):
                    m=A.register(asset,out,out.with_suffix('.action.json'),row['collection'],row['armature'],'CC0','Studio fixture',str(bound),rebind_receipt=out.with_suffix('.receipt.json'));dep=requirements.revision('articulated_rig',asset);self.assertIn('native_wardrobe_cache',dep['capabilities']);self.assertIn('native_'+('cloth_bake' if mode=='cloth' else 'corrective_bake'),dep['capabilities'])
                    from production_engine import design_exploration as X
                    design={'subjects':[{'id':'actor','kind':'articulated_rig','description':'Fixture actor','route':'reuse','asset':asset,'revision':dep['revision']}],'instances':[{'id':'actor01','subject':'actor','size':[2,2,3],'interval':[0,12],'instance':'hero','capabilities':[]}],'requirements':[],'interfaces':[],'beats':[]}
                    state={'contract':{'progressive':{'design':design,'source':{'clock':{'fps':24},'beats':[]}}}}
                    diagnostic=X.registry_bake(state,'actor',{'kind':'articulated_rig','id':asset,'revision':dep['revision']})
                    self.assertEqual(len(diagnostic['frames']),12);self.assertEqual(X.inspection_frames(12),[0,5,11]);self.assertEqual(diagnostic['articulated']['subject']['asset'],asset)
                    actor=SimpleNamespace(name='hero');scene=SimpleNamespace(actors=[actor],duration=.5,production_fps=24)
                    with patch('rigging_engine.contact_craft.configure'):A.bind(scene,{'hero':{'asset':asset}})
                    scene.duration=.6
                    with self.assertRaisesRegex(ValueError,'exact local frame clock'):A.bind(scene,{'hero':{'asset':asset}})
                script=self.root/('cache_adopt_'+mode+'.py')
                script.write_text('import bpy,sys\nfrom pathlib import Path\nsys.path.insert(0,'+repr(str(ROOT))+')\nfrom rigging_engine import native_armature as A\nA.LIB=Path('+repr(str(registry))+')\nbpy.ops.wm.read_factory_settings(use_empty=True)\nscene=bpy.context.scene;scene.render.fps=24\nproxy=bpy.data.objects.new("proxy",None);scene.collection.objects.link(proxy)\ncoll=bpy.data.collections.new("proxy_parts");scene.collection.children.link(coll)\n_,m,doc=A.get('+repr(asset)+')\nreport={}\nframes=[{"actors":{"hero":{"loc":[0,0,0],"yaw":0}}} for _ in range(12)]\ndata={"articulated":{"hero":{"asset":m["id"],"files":m["files"],"scale":1}},"fps":24,"frames":frames}\nupdate=A.install(bpy,scene,{"hero":{"root":proxy,"collection":coll}},data,report)\nupdate({"actors":{"hero":{"vis":True}}})\nmeasured=report["articulated_loaded"]["hero"]["measured"]["wardrobe_cache"]\nassert measured["frames"]==12 and measured["minimum_sampled_normal_clearance"]>=.005-1e-5\nvisible=[o for o in scene.objects if o.type=="MESH" and o.get("studio_articulated_instance")=="hero"]\nassert len(visible)==3 and sum(bool(o.get("studio_wardrobe_cache")) for o in visible)==1\nfrom reference_engine.common import write\nwrite(Path(__file__).with_suffix(".report.json"),report)\nif measured["mode"]=="cloth":\n from rigging_engine.native_garment import verify_actor_cache\n d,m,doc=A.get(m["id"]);cache=A.verify_rebind_receipt(A.read(d/"rebind_receipt.json"),d/"model.blend",doc,m["collection"],m["armature"])["cache"]\n frames[1]["actors"]["hero"]["loc"]=[1,0,0]\n try:verify_actor_cache(bpy,scene,visible,cache,data,"hero",1)\n except ValueError as e:assert "stationary" in str(e)\n else:raise AssertionError("Moving root incorrectly accepted")\n',encoding='utf8')
                run=subprocess.run([self.exe,'--background','--factory-startup','--disable-autoexec','-t','2','--python-exit-code','1','--python',str(script)],capture_output=True,timeout=90)
                self.assertEqual(run.returncode,0,(run.stdout+run.stderr).decode(errors='replace')[-8000:])
                native_report=read(script.with_suffix('.report.json'));binding={'id':'wardrobe','kind':'articulated_rig','instance':'hero','asset_id':asset,'dependency':dep,'spans':[]};bake={'requirement_bindings':[binding],'frames':[{}]*12,'articulated':{'hero':{'scale':1}}};native_report['required_features_loaded']=[{'id':'wardrobe','kind':'articulated_rig','instance':'hero','asset_id':asset,'revision':dep['revision']}]
                with patch.object(A,'LIB',registry):
                    requirements.verify_render(bake,native_report)
                    native_report['articulated_loaded']['hero']['measured']['wardrobe_cache'].pop('minimum_sampled_normal_clearance')
                    with self.assertRaisesRegex(ValueError,'garment clearance'):requirements.verify_render(bake,native_report)
    def test_dynamic_cloth_and_actual_corrective_frame_cache(self):
        source=self.root/'cloth_source.blend';base={'schema':'studio-native-garment-bake/v1','source_sha256':digest(source),'garment':'Garment','colliders':['Platform'],'first':1,'last':12,'maximum_correction':.15}
        for mode,extras in [('cloth',{'clearance':.01,'pin_group':'Pins','quality':8}),('corrective',{'clearance':.4})]:
            _,r=self.execute('garment-bake',source,{**base,'mode':mode,**extras},mode);r=r['meshes']['Garment__StudioBake'];self.assertTrue(r['replayed']);self.assertEqual(len(r['frames']),12);self.assertGreaterEqual(min(x['minimum_sampled_normal_clearance'] for x in r['frames'].values()),extras['clearance']-1e-5)
            if mode=='cloth':self.assertGreater(r['native_simulation_displacement'],.1)
            else:self.assertGreater(max(x['maximum_correction'] for x in r['frames'].values()),.04)
    def test_real_starter_rig_rest_edit(self):
        from character_engine.starter_library import asset
        try:source,_=asset('rigs','robloxian_2')
        except (ValueError,FileNotFoundError,KeyError):self.skipTest('Private Starter resource not installed')
        i=self.inspect(source,'starter',starter='robloxian_2');g=i['meshes']['Torso'];spec={'source_sha256':i['source_sha256'],'meshes':{'Torso':{'geometry_sha256':g['geometry_sha256'],'regions':{'upper':{'min':[0,0,.65],'max':[1,1,1],'feather':.06}},'operations':[{'tool':'scale','region':'upper','factor':[1.06,1,1],'strength':.6}]}}}
        _,r=self.execute('edit',source,spec,'starter_edit',starter='robloxian_2');m=r['meshes']['Torso'];self.assertNotEqual(m['before_sha256'],m['after_sha256']);self.assertEqual(m['operation']['base_topology'],m['operation']['ordered_topology']);self.assertEqual(digest(source),i['source_sha256'])
    def test_reject_stale_source_without_output(self):
        source=self.root/'unbound.blend';out=self.root/'stale.blend';spec={'source_sha256':'0'*64,'meshes':{'Body':{'geometry_sha256':'0'*64,'regions':{},'operations':[{'tool':'move','strength':1}]}}}
        with self.assertRaises(ValueError):foundation_native('edit',source,out,edits=spec)
        self.assertFalse(out.exists())
