"""Deterministic articulated mechanisms and conservative swept clearance.

A mechanism system couples existing physical components in an open hierarchy,
with optional servo dynamics and transmission ratios. It retains the authored
program clock. Motion between substep samples is the linear matrix blend
implemented by the native shape-key adapter; its swept AABB bound is exact
for that interpolated mesh, not a general collision/contact solver.
"""
import math
from .contracts import *
from .mechanisms import cross,sub,add,scale,norm

def identity():return [[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.]]
def apply(M,p):return [sum(row[i]*p[i] for i in range(3))+row[3] for row in M]
def compose(A,B):return [[sum(A[i][k]*B[k][j] for k in range(3))+(A[i][3] if j==3 else 0.) for j in range(4)] for i in range(3)]
def joint(row,q):
    a=row['axis'];p=row['local_pivot'];M=identity()
    if row['kind']=='slider':
        for i in range(3):M[i][3]=a[i]*q
    else:
        angle=math.radians(q);c=math.cos(angle);s=math.sin(angle)
        # Rodrigues in the rest coordinate system of the authored carrier.
        for j in range(3):
            e=[float(i==j) for i in range(3)];v=add(add(scale(e,c),scale(cross(a,e),s)),scale(a,a[j]*(1-c)))
            for i in range(3):M[i][j]=v[i]
        for i in range(3):M[i][3]=p[i]-sum(M[i][j]*p[j] for j in range(3))
    return M

def validate(spec,rows):
    raw=spec.get('mechanism_system')
    if raw is None:return None
    require(rows,'Mechanism system requires physical actuators')
    fields(raw,('substeps','parents','couplings','servos','clearances','max_interpolation_error'),('contact_stops',),label='mechanism system')
    integer(raw['substeps'],2,32,'mechanism substeps')
    number(raw['max_interpolation_error'],.000001,.1,'mechanism interpolation error')
    names=set(rows)
    for k in ('parents','couplings','servos'):
        require(isinstance(raw[k],dict) and set(raw[k])<=names,'Unknown mechanism '+k)
    parents=raw['parents'];couplings=raw['couplings'];servos=raw['servos']
    for k,v in parents.items():require(v in names and v!=k,'Invalid linkage parent')
    for k,v in couplings.items():
        fields(v,('driver','ratio','offset'),label='mechanical coupling')
        require(v['driver'] in names and v['driver']!=k and k not in servos,'Coupled joint must have a single motion owner')
        number(v['ratio'],-100,100,'transmission ratio');number(v['offset'],-1000,1000,'transmission offset')
        require(v['ratio']!=0,'Zero-ratio transmission')
    for k,v in servos.items():
        fields(v,('mass','stiffness','damping','initial_velocity'),label='servo')
        number(v['mass'],.001,10000,'effective mass/inertia')
        number(v['stiffness'],.001,100000,'servo stiffness')
        number(v['damping'],0,100000,'servo damping')
        number(v['initial_velocity'],-10000,10000,'initial velocity')
    def order(edges):
        remaining=set(rows);out=[]
        while remaining:
            ready=sorted(n for n in remaining if n not in edges or edges[n] in out)
            require(ready,'Cyclic mechanism dependency')
            out.extend(ready);remaining-=set(ready)
        return out
    order(parents);order({n:r['driver'] for n,r in couplings.items()})
    components={r['id'] for r in spec['components']};pairs=set();ids=set();clearances=raw['clearances']
    require(isinstance(clearances,list) and 1<=len(clearances)<=128,'Declare forbidden component pairs and required clearance')
    for c in clearances:
        fields(c,('id','a','b','distance'),label='linkage clearance')
        name=identifier(c['id']);pair=tuple(sorted((c['a'],c['b'])))
        require(name not in ids and pair not in pairs and c['a']!=c['b'] and set(pair)<=components,'Invalid or duplicate clearance pair')
        ids.add(name);pairs.add(pair);number(c['distance'],.000001,100,'clearance')
    stops=raw.get('contact_stops',{})
    require(isinstance(stops,dict) and set(stops)<=ids,'Contact stop must name a declared clearance')
    if stops:
        require(len(servos)==1 and set(rows)==set(servos)|set(couplings),'Contact-limited linkage requires one independent servo and dependent coupled joints')
        driver=next(iter(servos))
        for name,row in stops.items():
            fields(row,('restitution',),label='mechanism contact stop')
            number(row['restitution'],0,1,'mechanism stop restitution')
        for name in couplings:
            current=name
            while current in couplings:current=couplings[current]['driver']
            require(current==driver,'Contact-limited coupling does not descend from servo')
    return raw

def _clock(spec,rows):
    from .behavior import Program
    programs={k:Program(v) for k,v in spec['programs'].items()}
    clocks={(programs[r['program']].spec['fps'],programs[r['program']].spec['frames']) for r in rows.values()}
    require(len(clocks)==1,'Mechanism system requires a common clock')
    return programs,next(iter(clocks))

def simulate(spec,rows,mesh=None,mappings=None):
    raw=validate(spec,rows)
    if raw is None:return None
    programs,(fps,frames)=_clock(spec,rows);substeps=raw['substeps'];count=(frames-1)*substeps+1
    require(count*len(rows)<=131072,'Mechanism simulation sample budget exceeded')
    parents=raw['parents'];couplings=raw['couplings'];servos=raw['servos']
    # Pre-evaluate exact canonical program states; numeric trajectories are
    # sampled continuously, while state/event-controlled fields remain held.
    from .behavior import _sample
    cache={name:[p.at(f)['data'] for f in range(frames)] for name,p in programs.items()}
    def targets(step):
        f=step/substeps;i=min(frames-1,step//substeps);out={}
        for n,r in rows.items():
            p=programs[r['program']];key=r['field'];target=cache[r['program']][i][key]
            if key in p.spec['tracks'] and step%substeps:target=_sample(p.spec['tracks'][key],f)
            out[n]=number(target,*r['limits'],'mechanism target '+n)
        for n,c in couplings.items():
            require(abs(out[n]-(c['ratio']*out[c['driver']]+c['offset']))<=1e-6,'Coupled target conflicts with protected program: '+n)
        return out
    def order(edges):
        out=[]
        while len(out)<len(rows):
            out.extend(n for n in sorted(rows) if n not in out and (n not in edges or edges[n] in out))
        return out
    motion_order=order({n:c['driver'] for n,c in couplings.items()});tree_order=order(parents)
    stops=raw.get('contact_stops',{});impact_rows=[]
    if stops:
        require(mesh is not None and mappings is not None,'Contact stops require actual physical geometry')
        from .mechanisms import _base_position
        component_vertices={}
        for name,row in mappings.items():
            indices=component_vertices.setdefault(name.split(':',1)[0],set())
            for face in row['triangles']:indices.update(mesh['faces'][face])
        moving={r['component']:n for n,r in rows.items()};driver=next(iter(servos))
        stop_pairs=[c for c in raw['clearances'] if c['id'] in stops]
        used={c for pair in stop_pairs for c in (pair['a'],pair['b'])}
        vertices={k:[_base_position(mesh,i) for i in sorted(component_vertices[k])] for k in used}
        require(sum(map(len,vertices.values()))*count*32<=32_000_000,'Mechanism contact search budget exceeded')
        def transforms_for(values):
            T={}
            for n in tree_order:
                J=joint(rows[n],values[n]);T[n]=compose(T[parents[n]],J) if n in parents else J
            return T
        def boxes_for(T):
            out={}
            for c,v in vertices.items():
                P=[apply(T[moving[c]],p) for p in v] if c in moving else v
                out[c]=[[min(p[j] for p in P) for j in range(3)],[max(p[j] for p in P) for j in range(3)]]
            return out
        def coupled(value):
            out={driver:value}
            for n in motion_order:
                if n!=driver:
                    c=couplings[n];out[n]=c['ratio']*out[c['driver']]+c['offset']
            return out
        def swept_fail(A,B):
            failed=[]
            for c in stop_pairs:
                a,b=c['a'],c['b']
                box=lambda n:[[min(x,y) for x,y in zip(A[n][0],B[n][0])],[max(x,y) for x,y in zip(A[n][1],B[n][1])]]
                u,v=box(a),box(b)
                gap=math.sqrt(sum(max(0.,u[0][i]-v[1][i],v[0][i]-u[1][i])**2 for i in range(3)))
                if gap<c['distance']:failed.append(c['id'])
            return failed
    q=targets(0);velocity={n:servos.get(n,{}).get('initial_velocity',0.) for n in rows};samples=[]
    dt=1/(fps*substeps)
    for i in range(count):
        wanted=targets(i);previous_q=dict(q)
        for n in motion_order:
            if n in couplings:
                c=couplings[n];q[n]=c['ratio']*q[c['driver']]+c['offset']
            elif n in servos and i:
                s=servos[n];m,k,b=s['mass'],s['stiffness'],s['damping']
                # Stable implicit Euler on M q'' + b q' + k(q-target)=0.
                # Limit violations are rejected, not silently clamped.
                v=(m*velocity[n]+dt*k*(wanted[n]-q[n]))/(m+dt*b+dt*dt*k)
                q[n]+=dt*v;velocity[n]=v
            elif n not in servos:q[n]=wanted[n]
            number(q[n],*rows[n]['limits'],'Mechanism simulated travel '+n)
        if stops:
            previous_boxes=boxes_for(transforms_for(previous_q))
            proposed_boxes=boxes_for(transforms_for(q))
            failed=swept_fail(previous_boxes,proposed_boxes)
            if failed:
                require(i>0 and not swept_fail(previous_boxes,previous_boxes),'Mechanism begins inside a protected contact stop')
                low,high=0.,1.;a,b=previous_q[driver],q[driver]
                for _ in range(28):
                    mid=(low+high)/2;trial=coupled(a+(b-a)*mid)
                    if swept_fail(previous_boxes,boxes_for(transforms_for(trial))):high=mid
                    else:low=mid
                incoming=velocity[driver];q=coupled(a+(b-a)*low)
                coeff=min(stops[n]['restitution'] for n in failed);velocity[driver]=-incoming*coeff
                impact_rows.append({'sample':i,'pairs':sorted(failed),'fraction':low,'joint':driver,'position':q[driver],'incoming_velocity':incoming,'outgoing_velocity':velocity[driver]})
                for n in rows:number(q[n],*rows[n]['limits'],'Contact-limited mechanism travel')
        transforms={}
        for n in tree_order:
            J=joint(rows[n],q[n]);transforms[n]=compose(transforms[parents[n]],J) if n in parents else J
        samples.append({'values':dict(q),'transforms':transforms})
    result={'fps':fps,'frames':frames,'substeps':substeps,'samples':samples,'clearances':{},'maximum_interpolation_error':0.}
    if stops:result['contact_stops']=impact_rows
    if mesh is None:return result
    from .mechanisms import _base_position
    component_vertices={}
    for name,row in mappings.items():
        component=name.split(':',1)[0];indices=component_vertices.setdefault(component,set())
        for face in row['triangles']:indices.update(mesh['faces'][face])
    moving={r['component']:n for n,r in rows.items()}
    used={c for pair in raw['clearances'] for c in (pair['a'],pair['b'])}|set(moving)
    work=sum(len(component_vertices[c]) for c in used)*count
    require(work<=4_000_000,'Linkage clearance geometry work budget exceeded')
    vertices={k:[_base_position(mesh,i) for i in sorted(component_vertices[k])] for k in used}
    def box(p):return [[min(v[i] for v in p) for i in range(3)],[max(v[i] for v in p) for i in range(3)]]
    def union(A,B):return [[min(a,b) for a,b in zip(A[0],B[0])],[max(a,b) for a,b in zip(A[1],B[1])]]
    def distance(A,B):return math.sqrt(sum(max(0.,A[0][i]-B[1][i],B[0][i]-A[1][i])**2 for i in range(3)))
    previous=None;prev_matrix=None;minima={c['id']:math.inf for c in raw['clearances']};error=0.
    for s in samples:
        boxes={};matrices={}
        for c,v in vertices.items():
            M=s['transforms'][moving[c]] if c in moving else identity();matrices[c]=M;boxes[c]=box([apply(M,p) for p in v])
            if prev_matrix and c in moving:
                # Midpoint linear matrix interpolation changes edge lengths.
                # Spectral norm of A^T A-I bounds length distortion for all
                # vectors. Frobenius is a conservative upper bound; multiply
                # by component diameter to bound absolute edge distortion.
                A=[[(prev_matrix[c][i][j]+M[i][j])/2 for j in range(3)] for i in range(3)]
                E=math.sqrt(sum((sum(A[k][i]*A[k][j] for k in range(3))-(i==j))**2 for i in range(3) for j in range(3)))
                bounds=box(v);diameter=math.dist(*bounds)
                error=max(error,diameter*E)
        require(error<=raw['max_interpolation_error'],'Linkage subframe interpolation exceeds declared rigidity tolerance')
        for c in raw['clearances']:
            a,b=c['a'],c['b'];A=union(previous[a],boxes[a]) if previous else boxes[a];B=union(previous[b],boxes[b]) if previous else boxes[b]
            gap=distance(A,B);require(gap+1e-9>=c['distance'],'Swept clearance cannot be certified: '+c['id'])
            minima[c['id']]=min(minima[c['id']],gap)
        previous=boxes;prev_matrix=matrices
    result['clearances']={k:{'minimum_swept_aabb_gap':v,'scope':'conservative clearance for actual linear substep interpolation'} for k,v in minima.items()}
    result['maximum_interpolation_error']=error
    return result

def install(bpy,ob,rows,system,mesh,timeline):
    from mathutils import Vector
    from .mechanisms import _base_position
    require(ob.data.shape_keys is None,'Linkage carrier already has a deformation owner')
    count=len(mesh['verts']);require(count==len(ob.data.vertices) and count*(1+12*len(rows))<=2_000_000,'Linkage native shape budget exceeded')
    basis=ob.shape_key_add(name='Basis',from_mix=False);steps=system['substeps'];first=timeline['first_frame'];end=timeline['end_frame']
    for n,r in rows.items():
        keys=[];matrices=[s['transforms'][n] for s in system['samples']]
        amount=max(1.,max(abs(M[i][3]) for M in matrices for i in range(3)))
        for i in range(3):
            for j in range(4):
                k=ob.shape_key_add(name=f'Link_{n}_{i}_{j}',from_mix=False);k.slider_min=-2;k.slider_max=2
                for idx in r['vertices']:
                    v=list(basis.data[idx].co);require(math.dist(v,_base_position(mesh,idx))<=1e-5,'Linkage base coordinates differ')
                    v[i]+=v[j] if j<3 else amount;k.data[idx].co=Vector(v)
                keys.append((i,j,k))
        for index in range(first*steps,(end-1)*steps+1):
            M=matrices[index]
            for i,j,k in keys:
                k.value=M[i][j]-(i==j) if j<3 else M[i][j]/amount
                k.keyframe_insert('value',frame=1+index/steps-first,group=n)
    from visual_asset_engine.construction.native_publication import curves
    for curve in curves(ob.data.shape_keys.animation_data.action):
        for key in curve.keyframe_points:key.interpolation='LINEAR'
    ob['studio_fabricated_mechanisms']=True
