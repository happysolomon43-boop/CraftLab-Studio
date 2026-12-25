"""Native interoperability host transactions. Native evidence must come from configured Blender.
Bundles are construction candidates, never a new registry or accepted publication.
"""
import argparse,json,os,shutil,subprocess,tempfile
from blender_runtime import run_native
from pathlib import Path
from reference_engine.common import ROOT,read,write,digest
from production_engine.workspace import reservation
from . import contracts as c
from .coordinates import require,managed_glb,validate as coordinate

MAX_INPUT=512*1024*1024
MAX_BUNDLE=2*1024*1024*1024


def regular(p):
    p=Path(p).expanduser();require(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=MAX_INPUT,'Expected bounded local regular file: '+str(p));return p.resolve(strict=True)


def local_path(base,p):
    p=Path(p).expanduser();return regular(p if p.is_absolute() else base/p)


def copy_exact(src,dest):
    src=regular(src);before=digest(src);dest.parent.mkdir(parents=True,exist_ok=True);require(not dest.exists(),'Duplicate input name')
    shutil.copyfile(src,dest);require(digest(dest)==before and digest(src)==before,'Source changed during snapshot');return before


def scan(root):
    root=Path(root);require(root.is_dir() and not root.is_symlink(),'Expected local bundle directory')
    entries={};size=0
    for p in sorted(root.rglob('*')):
        require(not p.is_symlink(),'Symlink in native bundle')
        if p.is_dir():continue
        require(p.is_file(),'Unsupported bundle member');size+=p.stat().st_size;require(size<=MAX_BUNDLE,'Bundle exceeds size budget')
        rel=p.relative_to(root).as_posix()
        if rel!='manifest.json':entries[rel]=digest(p)
    return entries


def worker(stage,job):
    from visual_asset_engine.modeling.native_host import command
    args=command();exe=Path(args[0]).resolve(strict=True);binary_sha=digest(exe);args.insert(1,'--background');request=stage/'worker_request.json';receipt=stage/'worker_receipt.json'
    write(request,job)
    try:
        run_native(args+['--python-exit-code','1','--python',str(ROOT/'blender/studio_interop_worker.py'),'--',str(request),str(receipt)],check=True,timeout=900)
        r=read(receipt);require(r.get('schema')=='studio-native-worker/v1' and r.get('reopened') is True,'Native save/reopen evidence missing')
        from blender_runtime import require_version
        require_version(r['runtime']);require(digest(exe)==binary_sha,'Configured Blender binary changed during native operation');r['runtime_sha256']=binary_sha;return r
    finally:
        request.unlink(missing_ok=True);receipt.unlink(missing_ok=True)


def _matrix(value):
    require(isinstance(value,list) and len(value)==4,'Invalid native matrix')
    for row in value:c.vec(row,4)
    require(all(abs(x-y)<=1e-6 for x,y in zip(value[3],[0,0,0,1])),'Invalid affine matrix')


def _mesh_row(row,materials):
    g=c.geometry(row['mesh']);require(set(g['material_slots'])<=set(materials),'Unknown native material')
    prop=row['mesh_properties'];require(isinstance(prop,dict) and set(prop)=={'edges','attributes','active_uv','render_uv','custom_normals'},'Invalid mesh properties')
    require(isinstance(prop['edges'],list) and all(isinstance(e,list) and len(e)==2 and all(type(i) is int and 0<=i<len(g['vertices']) for i in e) for e in prop['edges']),'Invalid captured edges')
    require(isinstance(prop['attributes'],dict) and (prop['active_uv'] is None or prop['active_uv'] in g['uv_layers']) and isinstance(prop['render_uv'],list) and set(prop['render_uv'])<=set(g['uv_layers']) and type(prop['custom_normals']) is bool,'Invalid captured attributes/UV selection')
    require(isinstance(row['normals'],list) and len(row['normals'])==sum(map(len,g['faces'])),'Missing captured corner normals')
    for n in row['normals']:c.vec(n)
    return g


def validate_snapshot(s):
    require(isinstance(s,dict) and set(s)=={'schema','frames','clock','components','materials','samples','interfaces'} and s['schema']=='studio-native-snapshot/v1','Invalid native snapshot')
    c.frames(s['frames']);require(isinstance(s['components'],dict) and 1<=len(s['components'])<=128 and isinstance(s['materials'],dict),'Invalid native component/material map')
    require(isinstance(s['clock'],dict) and set(s['clock'])=={'fps','fps_base'} and type(s['clock']['fps']) is int and s['clock']['fps']>0 and c.number(s['clock']['fps_base']) and s['clock']['fps_base']>0,'Invalid native diagnostic clock')
    from reference_engine.common import identifier
    for k,row in s['components'].items():
        identifier(k);require(row['type'] in ('MESH','EMPTY','ARMATURE') and (row['parent'] is None or row['parent'] in s['components']),'Invalid native component reference')
        for key in ('world','basis','parent_inverse'):_matrix(row[key])
        if row['type']=='MESH':
            g=_mesh_row(row,s['materials']);groups=row['groups'];weights=row['weights'];require(isinstance(groups,list) and len(groups)==len(set(groups)) and len(weights)==len(g['vertices']),'Invalid weight group mapping')
            for vertex in weights:
                require(isinstance(vertex,list) and all(isinstance(w,list) and len(w)==2 and type(w[0]) is int and 0<=w[0]<len(groups) and c.number(w[1]) and 0<=w[1]<=1 for w in vertex),'Invalid captured weight')
            for key in row['shape_keys']:
                require(len(key['positions'])==len(g['vertices']),'Shape-key topology mismatch');[c.vec(v) for v in key['positions']]
        else:require(row['mesh'] is None,'Nonmesh geometry')
        if row['type']=='ARMATURE':
            for b,bone in row['bones'].items():
                require(bone['parent'] is None or bone['parent'] in row['bones'],'Missing rest-bone parent');c.vec(bone['head']);c.vec(bone['tail']);_matrix(bone['matrix'])
    # Parent hierarchy validation is independent of the production task graph.
    for k in s['components']:
        seen=set();p=k
        while p is not None:
            require(p not in seen,'Cyclic native hierarchy');seen.add(p);p=s['components'][p]['parent']
    require(isinstance(s['samples'],list) and [x['frame'] for x in s['samples']]==s['frames'],'Missing evaluated samples')
    for sample in s['samples']:
        require(set(sample)=={'frame','components','interfaces'} and set(sample['components'])==set(s['components']) and set(sample['interfaces'])==set(s['interfaces']),'Evaluated component/interface mismatch')
        for i in sample['interfaces'].values():
            require(set(i)=={'point','direction'},'Invalid evaluated interface');c.vec(i['point']);direction=c.vec(i['direction']);require(abs(c.dot(direction,direction)-1)<=1e-5,'Invalid evaluated interface direction')
        for k,row in sample['components'].items():
            _matrix(row['world'])
            if s['components'][k]['type']=='MESH':_mesh_row(row,s['materials'])
            else:require(row['mesh'] is None,'Nonmesh evaluated geometry')
            if s['components'][k]['type']=='ARMATURE':
                require(set(row['pose'])==set(s['components'][k]['bones']),'Evaluated pose bone mismatch');[_matrix(m) for m in row['pose'].values()]
    c.interfaces(s['interfaces'],s['components']);require(any(x['type']=='MESH' for x in s['components'].values()),'Native snapshot has no mesh')
    return s


def verify(root):
    root=Path(root);require(root.is_dir() and not root.is_symlink(),'Native bundle required');m=read(root/'manifest.json')
    require(isinstance(m,dict) and set(m)=={'schema','subject','revision','parent','operation','files','runtime','runtime_sha256','native_snapshot_sha256','status'} and m['schema']=='studio-native-interchange/v1' and m['status']=='construction_candidate','Unsupported native bundle')
    from reference_engine.common import identifier
    identifier(m['subject']);require(type(m['revision']) is int and m['revision']>=1 and m['operation'] in ('capture','refine'),'Invalid native revision')
    require((m['revision']==1 and m['parent'] is None and m['operation']=='capture') or (m['revision']>1 and isinstance(m['parent'],str) and len(m['parent'])==64 and m['operation']=='refine'),'Invalid parent revision')
    require(scan(root)==m['files'],'Bundle artifact missing, changed, or unexpected')
    require({'native.blend','snapshot.json','provenance.json'}<=set(m['files']),'Missing native artifact')
    with regular(root/'native.blend').open('rb') as f:require(f.read(7)==b'BLENDER','Not an uncompressed native Blender file')
    s=validate_snapshot(read(root/'snapshot.json'));require(c.token(s)==m['native_snapshot_sha256'],'Snapshot fingerprint mismatch')
    provenance=read(root/'provenance.json');inputs=provenance['input_hashes'];require(isinstance(inputs,dict) and all(m['files'].get(k)==v for k,v in inputs.items()),'Provenance input hash mismatch')
    if m['operation']=='capture':
        require('source_snapshot.json' in m['files'] and 'inputs/capture_request.json' in m['files'],'Missing original capture contract/evidence')
        request=c.capture_request(read(root/'inputs/capture_request.json'));require(request==provenance['capture'] and request['subject']==m['subject'] and set(request['components'])==set(s['components']),'Capture provenance mismatch')
        kind=request['source']['kind']
        if kind=='managed_glb':
            require({'inputs/model.glb','inputs/manifest.json'}<=set(inputs),'Missing original managed asset files')
            registered=read(root/'inputs/manifest.json');require(registered['asset']==request['source']['asset'] and all(inputs.get('inputs/'+k)==v for k,v in registered['files'].items()),'Managed original member provenance mismatch')
        else:
            suffix={'blend':'.blend','glb':'.glb','mesh':'.json'}[kind];require('inputs/source'+suffix in inputs,'Missing original source bytes')
            require(all('inputs/attachments/'+Path(x).name in inputs for x in request['source']['attachments']),'Missing original attachment bytes')
        coords=coordinate(provenance['coordinates_to_studs']);require(coords==coordinate(request['coordinates']),'Capture coordinate provenance mismatch')
        c.compare_conversion(validate_snapshot(read(root/'source_snapshot.json')),s,coords)
    else:
        require({'parent.blend','parent_manifest.json','parent_snapshot.json','parent_provenance.json','refine_request.json'}<=set(m['files']),'Missing parent construction evidence')
        pm=read(root/'parent_manifest.json');prior=validate_snapshot(read(root/'parent_snapshot.json'));rr=c.brush_request(read(root/'refine_request.json'))
        require(digest(root/'parent_manifest.json')==m['parent']==provenance['parent_manifest_sha256'] and pm['subject']==m['subject'] and pm['revision']+1==m['revision'],'Parent identity/revision mismatch')
        require(pm['native_snapshot_sha256']==c.token(prior) and pm['files']['native.blend']==m['files']['parent.blend'] and pm['files']['snapshot.json']==m['files']['parent_snapshot.json'] and pm['files']['provenance.json']==m['files']['parent_provenance.json'],'Parent artifact fingerprint mismatch')
        require(all(m['files'].get(k)==v for k,v in pm['files'].items() if k.startswith('inputs/')) and rr==provenance['refinement'],'Original construction input/refinement mismatch')
        c.compare_refine(prior,s,rr['component'],rr.get('normal_policy','preserve'))
    from blender_runtime import require_version
    require_version(m['runtime']);require(isinstance(m['runtime_sha256'],str) and len(m['runtime_sha256'])==64 and all(x in '0123456789abcdef' for x in m['runtime_sha256']),'Invalid runtime fingerprint')
    return {'subject':m['subject'],'revision':m['revision'],'status':'construction_candidate','integrity':'verified_file_hashes_and_snapshot_structure','native_recheck':False,'manifest_sha256':digest(root/'manifest.json')}


def publish(out,build):
    out=Path(out).expanduser().absolute();out.parent.mkdir(parents=True,exist_ok=True)
    with reservation(out.parent/('.'+out.name+'.interop_lock')):
        require(not out.exists() and not out.is_symlink(),'Native candidate destination exists')
        with tempfile.TemporaryDirectory(prefix='.studio-interop-',dir=out.parent) as tmp:
            stage=Path(tmp)/'candidate';stage.mkdir();build(stage);verify(stage)
            require(not out.exists(),'Native candidate destination appeared');stage.rename(out)
    return verify(out)


def finish(stage,subject,revision,parent,operation,result,provenance):
    s=validate_snapshot(result['snapshot']);write(stage/'snapshot.json',s);write(stage/'provenance.json',provenance)
    m={'schema':'studio-native-interchange/v1','subject':subject,'revision':revision,'parent':parent,'operation':operation,'files':scan(stage),'runtime':result['runtime'],'runtime_sha256':result['runtime_sha256'],'native_snapshot_sha256':c.token(s),'status':'construction_candidate'}
    write(stage/'manifest.json',m)


def capture(request,out):
    p=regular(request);d=c.capture_request(read(p));src=d['source'];kind=src['kind']
    def build(stage):
        attachments=[];expected=None;coords=coordinate(d['coordinates']);actual_kind=kind;managed_behavior=None
        if kind=='managed_glb':
            from physics_engine import assets
            directory,m=assets.get(src['asset']);require(m['schema']==2,'Managed source must have original GLB geometry')
            actual_kind='glb';derived=managed_glb(m['model']);require(coords==derived,'Explicit coordinate contract must match existing managed normalization')
            require(all(d['rights'][k]==m[k] for k in ('source','license','author')),'Managed asset rights metadata mismatch')
            for a in sorted(directory.iterdir()):copy_exact(a,stage/'inputs'/a.name)
            require(read(stage/'inputs/manifest.json')==m and all(digest(stage/'inputs'/k)==v for k,v in m['files'].items()),'Managed source changed during snapshot')
            source=stage/'inputs/model.glb';expected=[[-m['size'][0]/2,-m['size'][1]/2,0],[m['size'][0]/2,m['size'][1]/2,m['size'][2]]]
            attachments=[str(a.name) for a in directory.iterdir()]
            by_name={v:k for k,v in d['components'].items()};managed_behavior=m['behavior'];require(all(j['node'] in by_name for j in managed_behavior['joints'].values()),'Managed joint component is not mapped')
        else:
            origin=local_path(p.parent,src['path']);suffix={'blend':'.blend','glb':'.glb','mesh':'.json'}[kind];require(origin.suffix.lower()==suffix,'Source format mismatch');source=stage/'inputs'/('source'+suffix);copy_exact(origin,source)
            for name in src['attachments']:
                a=local_path(p.parent,name);copy_exact(a,stage/'inputs/attachments'/a.name);attachments.append(a.name)
        if actual_kind=='glb':
            c.static_glb(source)
        if actual_kind=='mesh':c.mesh_source(read(source),d['components'])
        if actual_kind=='blend':
            with source.open('rb') as f:require(f.read(7)==b'BLENDER','Only uncompressed native Blender source supported')
        # Preserve the authored input contract and procedural source artifacts byte-for-byte.
        copy_exact(p,stage/'inputs/capture_request.json');before=scan(stage)
        job={'operation':'capture','kind':actual_kind,'source':str(source),'output':str(stage/'native.blend'),'coordinates':coords,'components':d['components'],'frames':d['frames'],'interfaces':d['interfaces'],'expected_bounds':expected}
        result=worker(stage,job);require(all(digest(stage/k)==h for k,h in before.items()),'Native operation modified a source input')
        require(set(result['snapshot']['components'])==set(d['components']),'Native component identity mismatch')
        source_snapshot=validate_snapshot(result['source_snapshot']);c.compare_conversion(source_snapshot,result['snapshot'],coords);write(stage/'source_snapshot.json',source_snapshot)
        finish(stage,d['subject'],1,None,'capture',result,{'capture':d,'coordinates_to_studs':coords,'preserved_attachments':sorted(attachments),'managed_behavior_source':managed_behavior,'input_hashes':before,'limits':['native save/reopen and sampled inspection only','no scene publication or artistic acceptance','interfaces are authored anchors, not proven contact','managed joint declarations retained as source metadata; no animated joint implementation is implied']})
    return publish(out,build)


def refine(parent,request,out):
    parent=Path(parent).resolve(strict=True);dest=Path(out).expanduser().resolve();require(not dest.is_relative_to(parent) and not parent.is_relative_to(dest),'Parent and new candidate must be independent');v=verify(parent);m=read(parent/'manifest.json');expected=read(parent/'snapshot.json');p=regular(request);r=c.brush_request(read(p));require(r['component'] in expected['components'],'Unknown component')
    def build(stage):
        for k in m['files']:
            if k.startswith('inputs/'):copy_exact(parent/k,stage/k)
        copy_exact(p,stage/'refine_request.json');copy_exact(parent/'native.blend',stage/'parent.blend');copy_exact(parent/'manifest.json',stage/'parent_manifest.json');copy_exact(parent/'snapshot.json',stage/'parent_snapshot.json');copy_exact(parent/'provenance.json',stage/'parent_provenance.json');before=scan(stage)
        job={'operation':'refine','source':str(stage/'parent.blend'),'output':str(stage/'native.blend'),'frames':expected['frames'],'interfaces':expected['interfaces'],'expected':expected,'refinement':r}
        result=worker(stage,job);c.compare_refine(expected,result['snapshot'],r['component'],r.get('normal_policy','preserve'));require(all(digest(stage/k)==h for k,h in before.items()),'Native operation modified preserved inputs');require(verify(parent)['manifest_sha256']==v['manifest_sha256'],'Parent changed during refinement')
        finish(stage,m['subject'],m['revision']+1,v['manifest_sha256'],'refine',result,{'parent_manifest_sha256':v['manifest_sha256'],'refinement':r,'input_hashes':before,'invalidated':['target geometry','contact and clearance','production integration and cinematic evidence'],'limits':['rigged topology mutation is unsupported','native candidate only']})
    return publish(out,build)


def recheck(root):
    root=Path(root).resolve(strict=True);v=verify(root);expected=read(root/'snapshot.json')
    with tempfile.TemporaryDirectory(prefix='studio-interop-recheck-') as tmp:
        stage=Path(tmp);source=stage/'native.blend';copy_exact(root/'native.blend',source)
        result=worker(stage,{'operation':'recheck','source':str(source),'expected':expected,'frames':expected['frames'],'interfaces':expected['interfaces']})
        require(result['snapshot']==expected and verify(root)['manifest_sha256']==v['manifest_sha256'],'Native recheck mismatch')
    return {**v,'native_recheck':True,'runtime':result['runtime'],'runtime_sha256':result['runtime_sha256']}


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='action',required=True)
    a=sub.add_parser('capture');a.add_argument('request');a.add_argument('output')
    a=sub.add_parser('refine');a.add_argument('parent');a.add_argument('request');a.add_argument('output')
    for name in ('verify','recheck'):
        a=sub.add_parser(name);a.add_argument('bundle')
    args=ap.parse_args(argv)
    if args.action=='capture':result=capture(args.request,args.output)
    elif args.action=='refine':result=refine(args.parent,args.request,args.output)
    elif args.action=='verify':result=verify(args.bundle)
    else:result=recheck(args.bundle)
    print(json.dumps(result,indent=2));return 0


if __name__=='__main__':raise SystemExit(main())
