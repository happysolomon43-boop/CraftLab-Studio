"""Component Dynamics: spring motion on actual assembled accessory geometry.
Existing native physics recipe, evaluated attachment motion, conservative world-space guards.
"""
import math
from reference_engine.common import finite

SCHEMA='component-dynamics/v1'


def require(ok,msg):
    if not ok:raise ValueError('Component Dynamics: '+msg)


def validate_parts(parts,review):
    require(isinstance(parts,list) and all(isinstance(p,str) for p in parts) and len(parts)==len(set(parts)) and set(parts)<=set(review['attachments']),'secondary parts must name reviewed attachment regions')
    require(all(set(review['attachments'][p]['categories'])&{'hair','clothing'} for p in parts),'secondary region needs reviewed hair or clothing attachment')
    return parts


def supports(review,data):
    components=[a for a in data.get('accessories',[]) if a.get('category') in ('hair','clothing')]
    return bool(components) and all(a['part'] in review.get('secondary_parts',[]) for a in components)


def validate_tracks(scene,actor,spec):
    tracks=[s for s in getattr(scene,'physics_data',{}).get('secondary',[]) if s['actor']==actor.name]
    if not tracks:return
    require('atelier_avatar' in spec,'native proxy secondary tracks cannot target legacy Starter meshes')
    from roblox_adapter.characters.atelier import get_avatar
    from roblox_adapter.rigging.anatomy import get
    _,doc,_=get_avatar(spec['atelier_avatar']);review,_=get(spec['starter']);parts=review.get('secondary_parts',[])
    for s in tracks:
        matches=[a for a in doc['accessories'] if str(a['id'])==s['component']]
        require(len(matches)==1 and matches[0].get('category') in ('hair','clothing') and matches[0]['part'] in parts,'component needs a reviewed secondary attachment region: '+s['component'])


def basis(matrix):
    import numpy as np
    m=np.asarray(matrix,dtype=float);require(m.shape==(4,4) and np.isfinite(m).all() and np.allclose(m[3],[0,0,0,1],atol=1e-7),'invalid evaluated attachment transform')
    A=m[:3,:3];scale=np.linalg.norm(A,axis=0);require(np.all(scale>1e-6) and np.all(scale<1000),'unsupported evaluated component scale')
    R=A/scale;require(np.max(np.abs(R.T@R-np.eye(3)))<1e-4 and np.linalg.det(R)>0,'evaluated component shear or reflection unsupported')
    return m[:3,3],R,scale


def spring_samples(matrices,frames,role,fps,spec,wind_tracks=()):
    """Damped local spring driven by evaluated accessory acceleration and rotation.
    Output displacement is measured in world studs along the component's local X/Y axes.
    """
    import numpy as np
    from physics_engine.effects import envelope
    require(len(matrices)==len(frames) and finite(fps) and 0<fps<=240,'invalid secondary clock')
    dt=1/fps;steps=max(1,math.ceil(dt*240));h=dt/steps;pos=np.zeros(2);vel=np.zeros(2);prev=None;last_v=np.zeros(3);last_R=None;last_cut=None;last_visible=False;out=[]
    for i,(m,fr) in enumerate(zip(matrices,frames)):
        origin,R,scale=basis(m);visible=bool(fr['actors'][role].get('vis',True));cut=fr.get('cut',0);t=i/fps;reset=prev is None or cut!=last_cut or not visible or not last_visible
        v=np.zeros(3) if reset else (origin-prev)/dt;acc=np.zeros(3) if reset else R.T@(v-last_v)/dt
        if reset:omega=np.zeros(3);pos[:]=0;vel[:]=0
        else:
            # Axis-angle from the relative proper rotation, stable near 0 and pi.
            d=last_R.T@R;cos=max(-1.,min(1.,(float(np.trace(d))-1)/2));angle=math.acos(cos)
            if angle<1e-8:omega=np.zeros(3)
            elif abs(math.pi-angle)<1e-4:
                vals,vecs=np.linalg.eigh((d+d.T)/2);axis=vecs[:,int(np.argmax(vals))];axis*=1 if axis[int(np.argmax(np.abs(axis)))]>=0 else -1;omega=axis*angle/dt
            else:omega=np.array([d[2,1]-d[1,2],d[0,2]-d[2,0],d[1,0]-d[0,1]])*(angle/(2*math.sin(angle)*dt))
        wind=np.asarray(spec['wind'],float)+sum((np.asarray(e['wind'],float)*envelope(e,t) for e in wind_tracks),np.zeros(3));local_wind=R.T@wind
        target=np.clip((local_wind[:2]*np.array([.7+.3*math.sin(t*2.8+j*1.3) for j in (0,1)])-.06*acc[:2]-.12*omega[[1,0]])*spec['response'],-1,1)
        for _ in range(steps):
            vel+=(spec['stiffness']*(target-pos)-spec['damping']*vel)*h;pos+=vel*h
            exceeded=np.abs(pos)>1;pos=np.clip(pos,-1,1);vel[exceeded]=0
        active=spec['at']<=t<spec['until'] and visible;fade=min(1.,(t-spec['at'])/spec['fade_in'] if spec['fade_in'] else 1.,(spec['until']-t)/spec['fade_out'] if spec['fade_out'] else 1.) if active else 0.
        out.append([round(float(x)*spec['amplitude']*fade,8) for x in pos]);prev=origin;last_v=v;last_R=R;last_cut=cut;last_visible=visible
    return out


def weights(verts,anchor):
    import numpy as np
    v=np.asarray(verts,dtype=float);require(v.ndim==2 and v.shape[1]==3 and len(v)>0 and np.isfinite(v).all() and finite(anchor) and 0<=anchor<=.95,'invalid component vertices or pins')
    z=v[:,2];height=max(1e-8,float(np.ptp(z)));return np.maximum(0.,((float(z.max())-z)/height-anchor)/(1-anchor))**2


def unsafe(rest,moved,boxes,floor=None):
    """Conservative swept point vs evaluated *mesh AABB* guard, not mesh collision.
    Reject new interior entries or deeper baseline overlap, and new floor crossings.
    """
    import numpy as np
    delta=moved-rest
    require(floor is None or finite(floor),'invalid floor guard')
    if floor is not None and np.any(moved[:,2]<np.minimum(rest[:,2],floor)-1e-6):return True
    for box in boxes:
        lo=np.asarray(box['min'],float);hi=np.asarray(box['max'],float);require(lo.shape==(3,) and hi.shape==(3,) and np.isfinite(lo).all() and np.isfinite(hi).all() and np.all(hi>=lo),'invalid evaluated mesh AABB')
        # Use a small interior margin; degenerate surface bounds are not a volume.
        margin=np.minimum(.015,(hi-lo)*.1);lo=lo+margin;hi=hi-margin
        if np.any(hi-lo<1e-7):continue
        inside=np.all((rest>lo)&(rest<hi),axis=1);now=np.all((moved>lo)&(moved<hi),axis=1)
        if np.any(now&~inside):return True
        if np.any(inside):
            # Interior depth is the minimum of six affine face distances (concave on a segment).
            # A positive right derivative at the starting point means the point moves deeper,
            # even if the endpoint later exits the box.
            ds=np.column_stack((rest-lo,hi-rest));slopes=np.column_stack((delta,-delta));near=ds<=ds.min(axis=1)[:,None]+1e-8
            derivative=np.where(near,slopes,np.inf).min(axis=1)
            if np.any(inside&(derivative>1e-6)):return True
            depth=lambda v:np.minimum(v-lo,hi-v).min(axis=1)
            if np.any((inside&now)&(depth(moved)>depth(rest)+1e-6)):return True
        # Detect tunneling of point paths which both begin and end outside a box.
        parallel=np.abs(delta)<1e-12;outside_parallel=np.any(parallel&((rest<=lo)|(rest>=hi)),axis=1)
        d=np.where(parallel,1.,delta);a=(lo-rest)/d;b=(hi-rest)/d
        enter=np.where(parallel,-np.inf,np.minimum(a,b)).max(axis=1);leave=np.where(parallel,np.inf,np.maximum(a,b)).min(axis=1)
        if np.any(~inside&~outside_parallel&(np.maximum(enter,0.)<np.minimum(leave,1.)-1e-9)):return True
    return False


def guard(verts,pin,matrix,requested,boxes,floor=None):
    import numpy as np
    v=np.asarray(verts,float);pin=np.asarray(pin,float);origin,R,scale=basis(matrix);req=np.asarray(requested,float)
    require(v.shape==(len(pin),3) and req.shape==(2,) and np.isfinite(req).all() and np.isfinite(pin).all() and np.all((pin>=0)&(pin<=1)),'invalid secondary displacement request')
    rest=(v*scale)@R.T+origin
    applied=req.copy();reduced=0
    for _ in range(11):
        local=applied/scale[:2];delta=np.column_stack((pin*local[0],pin*local[1],np.zeros(len(pin))));moved=((v+delta)*scale)@R.T+origin
        if not unsafe(rest,moved,boxes,floor):break
        applied*=.5;reduced+=1
    else:applied[:]=0;local=applied;reduced=12
    return {'world':applied.tolist(),'local':local.tolist(),'reductions':reduced,'max_displacement':float(np.linalg.norm(applied))*float(pin.max())}


def plan(verts,matrices,boxes,frames,role,fps,spec,wind_tracks=()):
    require(len(matrices)==len(boxes)==len(frames) and len(verts)*len(frames)*max(1,max(map(len,boxes),default=0))<=20_000_000,'evaluated secondary geometry budget exceeded (split beat or simplify components)')
    pin=weights(verts,spec['anchor']);requested=spring_samples(matrices,frames,role,fps,spec,wind_tracks);rows=[]
    for i,(m,b,req,fr) in enumerate(zip(matrices,boxes,requested,frames)):
        ground=fr['actors'][role].get('starter_ground',{});floor=ground.get('root_z') if ground.get('weight',0)>=.999 else None
        row=guard(verts,pin,m,req,b,floor);require(max(map(abs,row['local']))<=2.,'local displacement exceeds shape-key budget');rows.append({'frame':i,'requested':req,**row})
    return pin.tolist(),rows


def validate_report(data,report):
    specs=data.get('physics',{}).get('atelier_secondary',[])
    if not specs:return
    require(len(data['frames'])<=1200,'evaluated secondary frame budget exceeded')
    actual=report.get('component_dynamics');require(isinstance(actual,dict),'missing evaluated component dynamics evidence')
    require(set(actual)=={s['actor'] for s in specs},'component dynamics actor mismatch')
    for role,rows in actual.items():
        expected=[s for s in specs if s['actor']==role];require(isinstance(rows,list) and len(rows)==len(expected),'missing component dynamics tracks')
        from roblox_adapter.characters.atelier import get_avatar
        _,doc,_=get_avatar(data['articulated'][role]['atelier_avatar'])
        import numpy as np
        for spec,row in zip(expected,rows):
            require(row.get('component')==spec['component'] and row.get('method')=='evaluated_attachment_spring_aabb_guard' and row.get('frames')==len(data['frames']),'component dynamics identity or clock mismatch')
            matches=[a for a in doc['accessories'] if str(a['id'])==spec['component']];require(len(matches)==1,'component geometry changed');verts=np.asarray(matches[0]['verts'],float)[:,[0,2,1]]*[1,-1,1]
            matrices=row.get('matrices');boxes=row.get('body_boxes');require(isinstance(matrices,list) and isinstance(boxes,list) and all(isinstance(b,list) and 1<=len(b)<=64 for b in boxes),'missing measured geometry')
            pin,calc=plan(verts,matrices,boxes,data['frames'],role,data['fps'],spec,[e for e in data['physics']['effects'] if e['kind']=='wind'])
            got=row.get('samples');require(isinstance(got,list) and len(got)==len(calc),'component samples missing')
            for a,b in zip(calc,got):
                require(a['frame']==b.get('frame') and a['reductions']==b.get('reductions') and all(isinstance(b.get(k),list) and len(b[k])==2 and np.allclose(a[k],b[k],atol=1e-6,rtol=0) for k in ('requested','world','local')) and finite(b.get('max_displacement')) and abs(a['max_displacement']-b['max_displacement'])<=1e-6 and finite(b.get('evaluated_vertex_error')) and 0<=b['evaluated_vertex_error']<=1e-4,'component dynamics residual or evidence mismatch')
