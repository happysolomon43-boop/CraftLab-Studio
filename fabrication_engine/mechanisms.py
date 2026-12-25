"""Canonical slider and hinge mechanisms on named physical components.

Native shape-key bases retain mesh identity and UVs. The hinge uses the sine
and one-minus-cosine terms of Rodrigues rotation, not a linear endpoint morph.
At canonical frames the entire moving component is checked against its
analytic rigid transform. No collision-free travel is inferred.
"""
import math
from .contracts import *

def norm(v):return math.sqrt(sum(x*x for x in v))
def cross(a,b):return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
def add(a,b):return [x+y for x,y in zip(a,b)]
def scale(a,v):return [x*v for x in a]
def sub(a,b):return [x-y for x,y in zip(a,b)]

def transform(p,axis,pivot,kind,value):
    if kind=='slider':return add(p,scale(axis,value))
    r=sub(p,pivot);a=math.radians(value)
    u=cross(axis,r);v=cross(axis,u)
    return add(p,add(scale(u,math.sin(a)),scale(v,1-math.cos(a))))

def validate(spec,mappings=None,mesh=None):
    from .behavior import Program
    raw=spec.get('mechanisms')
    if raw is None:return None
    require(isinstance(raw,dict) and 1<=len(raw)<=32,'Mechanism count outside budget')
    components={c['id'] for c in spec['components']};owners=set();result={}
    for key,r in sorted(raw.items()):
        identifier(key);fields(r,('component','kind','axis','pivot','limits','program','field'),label='physical mechanism')
        require(r['component'] in components and r['component'] not in owners,'Mechanism component must have one actuator');owners.add(r['component'])
        require(r['kind'] in ('hinge','slider'),'Unknown mechanism kind')
        axis=vector(r['axis'],3,-1,1,'mechanism axis');require(abs(norm(axis)-1)<=1e-6,'Mechanism axis must be normalized')
        pivot=vector(r['pivot'],3,-100,100,'mechanism pivot in authored Blender studs')
        limit=360 if r['kind']=='hinge' else 100
        lo,hi=vector(r['limits'],2,-limit,limit,'mechanism limits');require(lo<=0<=hi and lo<hi,'Mechanism limits must contain the authored rest position')
        require(r['program'] in spec.get('programs',{}),'Mechanism requires a canonical program')
        p=Program(spec['programs'][r['program']]);require(r['field'] in p.spec['initial'],'Unknown mechanism data field')
        require(type(p.spec['initial'][r['field']]) in (int,float),'Mechanism requires numeric data')
        for f in range(p.spec['frames']):number(p.at(f)['data'][r['field']],lo,hi,'Mechanism travel')
        result[key]=dict(r)
    if mappings is None:return result
    from .surfaces import triangles
    # The OBJ importer normalizes X/Y to the centre and Z to the base in
    # Blender coordinates. Compute the same authored origin exactly.
    verts=[v for c in spec['components'] for _,_,t,_ in triangles(c) for v in t]
    origin=[(min(p[i] for p in verts)+max(p[i] for p in verts))/2 if i<2 else min(p[i] for p in verts) for i in range(3)]
    all_owners={}
    for mapping,row in mappings.items():
        component=mapping.split(':',1)[0]
        for f in row['triangles']:
            for i in mesh['faces'][f]:
                require(i not in all_owners or all_owners[i]==component,'Mechanism needs component-independent vertex ownership')
                all_owners[i]=component
    for key,row in result.items():
        indices=sorted(i for i,c in all_owners.items() if c==row['component'])
        require(len(indices)>=3,'Mechanism component has no mapped vertices')
        row['vertices']=indices;row['local_pivot']=sub(row['pivot'],origin)
    return result

def _base_position(mesh,i):
    x,z,ny=mesh['verts'][i];return [x,-ny,z]

def expected(spec,row,frame):
    from .behavior import Program
    return Program(spec['programs'][row['program']]).at(frame)['data'][row['field']]

def install(bpy,ob,d,e,mesh,timeline):
    """Author actual native shape-key curves for the consuming canonical interval."""
    from reference_engine.common import read
    from .behavior import Program
    rows=e.get('mechanisms',{})
    if not rows:return
    if e.get('mechanism_system'):
        from .linkages import install as install_linkage
        install_linkage(bpy,ob,rows,e['mechanism_system'],mesh,timeline);return
    from mathutils import Vector
    require(ob.data.shape_keys is None,'Mechanism carrier already has an independent deformation owner')
    require(len(ob.data.vertices)==len(mesh['verts']),'Mechanism vertex identity changed')
    spec=read(d/'fabrication_recipe.json');first=timeline['first_frame'];end=timeline['end_frame']
    require(len(mesh['verts'])*(1+2*len(rows))<=2_000_000,'Mechanism shape-key geometry budget exceeded')
    basis=ob.shape_key_add(name='Basis',from_mix=False)
    for key,row in rows.items():
        p=Program(spec['programs'][row['program']]);axis=row['axis'];pivot=row['local_pivot'];kind=row['kind']
        if kind=='slider':
            # Scale the basis by the largest absolute travel; Blender's shape
            # key range remains [-1,1] even for large authored stud distances.
            amount=max(abs(x) for x in row['limits'])
            names=['Motion_'+key];deltas=lambda v:[scale(axis,amount)]
            weights=lambda a:[a/amount]
        else:
            names=['Sin_'+key,'Cos_'+key]
            def deltas(v):
                u=cross(axis,sub(v,pivot));return [u,cross(axis,u)]
            weights=lambda a:[math.sin(math.radians(a)),1-math.cos(math.radians(a))]
        keys=[]
        for name in names:
            k=ob.shape_key_add(name=name,from_mix=False);k.slider_min=-1;k.slider_max=2;keys.append(k)
        for i in row['vertices']:
            v=list(basis.data[i].co);require(math.dist(v,_base_position(mesh,i))<=1e-5,'Mechanism base coordinates differ from publication')
            for k,delta in zip(keys,deltas(v)):k.data[i].co=Vector(add(v,delta))
        for global_frame in range(first,end):
            values=weights(p.at(global_frame)['data'][row['field']])
            for k,v in zip(keys,values):
                k.value=v;k.keyframe_insert('value',frame=global_frame-first+1,group=key)
    action=ob.data.shape_keys.animation_data.action
    from visual_asset_engine.construction.native_publication import curves
    for curve in curves(action):
        for point in curve.keyframe_points:point.interpolation='LINEAR'
    # Mark the geometry so the consuming renderer can identify the exact
    # independent mechanism owner. No external driver or Python expression.
    ob['studio_fabricated_mechanisms']=True

def rows(bake,requested):
    from physics_engine import assets
    from reference_engine.common import read,digest
    for prop in bake.get('props',[]):
        if 'display_timeline' not in prop:continue
        d,m=assets.get(prop['asset'])
        if 'fabrication_evidence.json' not in m['files']:continue
        e=read(d/'fabrication_evidence.json')
        if not e.get('mechanisms'):continue
        mesh=read(d/'mesh.json');spec=read(d/'fabrication_recipe.json')
        for key,row in sorted(e['mechanisms'].items()):
            yield prop,d,e,mesh,spec,key,row,digest(d/'manifest.json')

def _evaluated(e,row,key,p,frame,point):
    system=e.get('mechanism_system')
    if system:
        from .linkages import apply
        sample=system['samples'][frame*system['substeps']]
        return sample['values'][key],apply(sample['transforms'][key],point)
    value=p.at(frame)['data'][row['field']]
    return value,transform(point,row['axis'],row['local_pivot'],row['kind'],value)

def render_measurements(bpy,scene,bake,loaded,requested):
    from .behavior import Program
    result=[]
    for prop,d,e,mesh,spec,key,row,revision in rows(bake,requested):
        root=loaded[prop['name']][1]
        obs=[o for o in [root,*root.children_recursive] if o.type=='MESH' and o.get('studio_fabricated_mechanisms')]
        require(len(obs)==1,'Native mechanism mesh missing or ambiguous')
        ob=obs[0];p=Program(spec['programs'][row['program']]);indices=row['vertices'];samples=[]
        first=prop['display_timeline']['first_frame']
        require(len(indices)*len(requested)<=2_000_000,'Native mechanism evaluation budget exceeded')
        for local in sorted(requested):
            scene.frame_set(local+1);bpy.context.view_layer.update()
            value,_=_evaluated(e,row,key,p,first+local,[0,0,0])
            ev=ob.evaluated_get(bpy.context.evaluated_depsgraph_get());me=ev.to_mesh()
            try:
                require(len(me.vertices)==len(mesh['verts']),'Mechanism topology changed')
                residual=max(math.dist(me.vertices[i].co,_evaluated(e,row,key,p,first+local,_base_position(mesh,i))[1]) for i in indices)
                require(residual<=.0001,'Native mechanism did not evaluate its rigid travel')
                witness=[indices[0],indices[len(indices)//2],indices[-1]]
                samples.append({'local_frame':local,'frame':first+local,'value':value,'maximum_residual':residual,'vertices':len(indices),'witness':{str(i):list(me.vertices[i].co) for i in witness}})
            finally:ev.to_mesh_clear()
        receipt={'instance':prop['name'],'revision':revision,'mechanism':key,'samples':samples}
        system=e.get('mechanism_system')
        if system:
            from .linkages import apply
            steps=system['substeps'];selected=set(requested)
            indices_steps=[(f,j) for f in sorted(selected) if f+1 in selected for j in range(1,steps)]
            require(len(indices)*len(indices_steps)<=2_000_000,'Native linkage substep evaluation budget exceeded')
            subframes=[]
            for local,j in indices_steps:
                scene.frame_set(local+1,subframe=j/steps);bpy.context.view_layer.update()
                index=(first+local)*steps+j;M=system['samples'][index]['transforms'][key]
                ev=ob.evaluated_get(bpy.context.evaluated_depsgraph_get());me=ev.to_mesh()
                try:
                    residual=max(math.dist(me.vertices[i].co,apply(M,_base_position(mesh,i))) for i in indices)
                    require(residual<=.0001,'Native linked component did not evaluate its substep transform')
                    witness=[indices[0],indices[len(indices)//2],indices[-1]]
                    subframes.append({'sample':index,'maximum_residual':residual,'witness':{str(i):list(me.vertices[i].co) for i in witness}})
                finally:ev.to_mesh_clear()
            receipt['subframe_samples']=subframes
        result.append(receipt)
    return result

def verify_render(bake,report):
    from .behavior import Program
    requested=report.get('still_frames')
    if requested is None:requested=range(*report.get('rendered_frame_range',[0,len(bake['frames'])]))
    requested=sorted(set(requested));expected=list(rows(bake,requested));actual=report.get('fabricated_mechanisms',[])
    require(len(expected)==len(actual),'Missing or unexpected mechanism evidence')
    for args,r in zip(expected,actual):
        prop,d,e,mesh,spec,key,row,revision=args;p=Program(spec['programs'][row['program']]);indices=row['vertices'];first=prop['display_timeline']['first_frame']
        require(r['instance']==prop['name'] and r['revision']==revision and r['mechanism']==key and [s['local_frame'] for s in r['samples']]==requested,'Mechanism identity or frame coverage differs')
        for s in r['samples']:
            f=first+s['local_frame'];value,_=_evaluated(e,row,key,p,f,[0,0,0])
            require(s['frame']==f and s['value']==value and s['vertices']==len(indices),'Mechanism canonical data differs')
            number(s['maximum_residual'],0,.0001,'evaluated mechanism residual')
            witnesses={str(i) for i in (indices[0],indices[len(indices)//2],indices[-1])}
            require(set(s['witness'])==witnesses,'Mechanism witness coverage differs')
            for i,v in s['witness'].items():
                require(math.dist(vector(v,3,-10000,10000,'mechanism witness'),_evaluated(e,row,key,p,f,_base_position(mesh,int(i)))[1])<=.0001,'Mechanism witness outside authored travel')
        system=e.get('mechanism_system')
        if system:
            from .linkages import apply
            steps=system['substeps'];selected=set(requested)
            expected_steps=[(first+f)*steps+j for f in requested if f+1 in selected for j in range(1,steps)]
            samples=r.get('subframe_samples')
            require(isinstance(samples,list) and [s['sample'] for s in samples]==expected_steps,'Missing native linkage substep evidence')
            witnesses={str(i) for i in (indices[0],indices[len(indices)//2],indices[-1])}
            for s in samples:
                M=system['samples'][s['sample']]['transforms'][key]
                number(s['maximum_residual'],0,.0001,'native linkage residual')
                require(set(s['witness'])==witnesses,'Linkage witness coverage differs')
                for i,v in s['witness'].items():
                    require(math.dist(vector(v,3,-10000,10000,'linkage witness'),apply(M,_base_position(mesh,int(i))))<=.0001,'Linkage substep witness differs')
        else:require('subframe_samples' not in r,'Unexpected linkage substep receipt')

