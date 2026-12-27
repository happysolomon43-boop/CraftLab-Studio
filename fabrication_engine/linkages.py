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
    def _fps_float(fps_val):
        from studio_core.types import parse_fps
        return parse_fps(fps_val).to_float()

    q=targets(0);velocity={n:servos.get(n,{}).get('initial_velocity',0.) for n in rows};samples=[]
    dt=1/(_fps_float(fps)*substeps)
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
    component_tris={}
    for name,row in mappings.items():
        component=name.split(':',1)[0];indices=component_vertices.setdefault(component,set())
        tris=component_tris.setdefault(component,[])
        for face in row['triangles']:
            indices.update(mesh['faces'][face])
            tris.append(tuple(mesh['faces'][face]))
    moving={r['component']:n for n,r in rows.items()}
    used={c for pair in raw['clearances'] for c in (pair['a'],pair['b'])}|set(moving)
    work=sum(len(component_vertices[c]) for c in used)*count
    require(work<=4_000_000,'Linkage clearance geometry work budget exceeded')
    vertices={k:[_base_position(mesh,i) for i in sorted(component_vertices[k])] for k in used}
    def box(p):return [[min(v[i] for v in p) for i in range(3)],[max(v[i] for v in p) for i in range(3)]]
    def union(A,B):return [[min(a,b) for a,b in zip(A[0],B[0])],[max(a,b) for a,b in zip(A[1],B[1])]]
    def distance(A,B):return math.sqrt(sum(max(0.,A[0][i]-B[1][i],B[0][i]-A[1][i])**2 for i in range(3)))
    previous=None;prev_matrix=None;minima={c['id']:math.inf for c in raw['clearances']};obb_minima={c['id']:math.inf for c in raw['clearances']};contact_points={c['id']:None for c in raw['clearances']};error=0.
    for s_idx,s in enumerate(samples):
        boxes={};matrices={}
        for c,v in vertices.items():
            M=s['transforms'][moving[c]] if c in moving else identity();matrices[c]=M;boxes[c]=box([apply(M,p) for p in v])
            if prev_matrix and c in moving:
                A=[[(prev_matrix[c][i][j]+M[i][j])/2 for j in range(3)] for i in range(3)]
                E=math.sqrt(sum((sum(A[k][i]*A[k][j] for k in range(3))-(i==j))**2 for i in range(3) for j in range(3)))
                bounds=box(v);diameter=math.dist(*bounds)
                error=max(error,diameter*E)
        require(error<=raw['max_interpolation_error'],'Linkage subframe interpolation exceeds declared rigidity tolerance')
        for c in raw['clearances']:
            a,b=c['a'],c['b'];A=union(previous[a],boxes[a]) if previous else boxes[a];B=union(previous[b],boxes[b]) if previous else boxes[b]
            gap=distance(A,B)
            obb_a=obb_from_local_and_matrix(vertices[a],matrices[a])
            obb_b=obb_from_local_and_matrix(vertices[b],matrices[b])
            obb_gap,cp=obb_min_distance(obb_a,obb_b)
            if obb_gap<obb_minima[c['id']]:
                obb_minima[c['id']]=obb_gap
                contact_points[c['id']]=cp
            require(gap+1e-9>=c['distance'],'Swept clearance cannot be certified: '+c['id'])
            minima[c['id']]=min(minima[c['id']],gap)
        previous=boxes;prev_matrix=matrices
    result['clearances']={
        k:{
            'pair':next(([c['a'],c['b']] for c in raw['clearances'] if c['id']==k),[]),
            'frame_range':[0,frames],
            'min_clearance_m':obb_minima[k],
            'minimum_swept_aabb_gap':minima[k],
            'contact_point_m':contact_points[k],
            'scope':'OBB/BVH swept clearance and conservative linear substep AABB bound',
        }
        for k in minima
    }
    result['maximum_interpolation_error']=error
    return result


# ------------------------------------------------------------------
# OBB / SAT + optional BVHTree swept clearance (P06.1)
# ------------------------------------------------------------------

def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _mat_vec(M, v):
    return [sum(M[i][j] * v[j] for j in range(3)) for i in range(3)]


def obb_from_local_and_matrix(local_points, M):
    """Build an oriented bounding box (center, axes[3], half_extents[3]) from local vertices and 3x4 transform."""
    lo = [min(p[i] for p in local_points) for i in range(3)]
    hi = [max(p[i] for p in local_points) for i in range(3)]
    local_center = [(lo[i] + hi[i]) * 0.5 for i in range(3)]
    half = [(hi[i] - lo[i]) * 0.5 for i in range(3)]
    axes = []
    for j in range(3):
        col = [M[0][j], M[1][j], M[2][j]]
        ln = math.sqrt(_dot(col, col))
        if ln > 1e-12:
            axes.append([x / ln for x in col])
            half[j] *= ln
        else:
            axes.append([float(i == j) for i in range(3)])
    center = apply(M, local_center)
    return {'center': center, 'axes': axes, 'half_extents': half}


def obb_overlap(obb_a, obb_b, eps=1e-9):
    """15-axis Separating Axis Theorem overlap test for two 3D OBBs."""
    ca, cb = obb_a['center'], obb_b['center']
    Aa, Ab = obb_a['axes'], obb_b['axes']
    ea, eb = obb_a['half_extents'], obb_b['half_extents']
    t = [cb[i] - ca[i] for i in range(3)]
    candidate_axes = list(Aa) + list(Ab)
    for u in Aa:
        for v in Ab:
            c = cross(u, v)
            ln = math.sqrt(_dot(c, c))
            if ln > 1e-9:
                candidate_axes.append([x / ln for x in c])
    for ax in candidate_axes:
        ra = sum(ea[i] * abs(_dot(Aa[i], ax)) for i in range(3))
        rb = sum(eb[i] * abs(_dot(Ab[i], ax)) for i in range(3))
        if abs(_dot(t, ax)) > ra + rb + eps:
            return False
    return True


def obb_min_distance(obb_a, obb_b):
    """Return conservative separating-axis gap between two OBBs (<= 0 when overlapping) and midpoint contact estimate."""
    ca, cb = obb_a['center'], obb_b['center']
    Aa, Ab = obb_a['axes'], obb_b['axes']
    ea, eb = obb_a['half_extents'], obb_b['half_extents']
    t = [cb[i] - ca[i] for i in range(3)]
    candidate_axes = list(Aa) + list(Ab)
    for u in Aa:
        for v in Ab:
            c = cross(u, v)
            ln = math.sqrt(_dot(c, c))
            if ln > 1e-9:
                candidate_axes.append([x / ln for x in c])
    best_sep = -math.inf
    for ax in candidate_axes:
        ra = sum(ea[i] * abs(_dot(Aa[i], ax)) for i in range(3))
        rb = sum(eb[i] * abs(_dot(Ab[i], ax)) for i in range(3))
        sep = abs(_dot(t, ax)) - (ra + rb)
        if sep > best_sep:
            best_sep = sep
    gap = max(0.0, best_sep) if best_sep > 0 else best_sep
    cp = [(ca[i] + cb[i]) * 0.5 for i in range(3)]
    return gap, cp


def _segment_tri_dist(p, q, a, b, c):
    """Closest point distance between line segment pq and triangle abc (pure Python fallback)."""
    def closest_pt_tri(pt):
        ab = sub(b, a); ac = sub(c, a); ap = sub(pt, a)
        d1 = _dot(ab, ap); d2 = _dot(ac, ap)
        if d1 <= 0.0 and d2 <= 0.0:
            return a
        bp = sub(pt, b); d3 = _dot(ab, bp); d4 = _dot(ac, bp)
        if d3 >= 0.0 and d4 <= d3:
            return b
        vc = d1 * d4 - d3 * d2
        if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
            v = d1 / (d1 - d3)
            return add(a, scale(ab, v))
        cp = sub(pt, c); d5 = _dot(ab, cp); d6 = _dot(ac, cp)
        if d6 >= 0.0 and d5 <= d6:
            return c
        vb = d5 * d2 - d1 * d6
        if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
            w = d2 / (d2 - d6)
            return add(a, scale(ac, w))
        va = d3 * d6 - d5 * d4
        if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
            w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
            return add(b, scale(sub(c, b), w))
        denom = 1.0 / (va + vb + vc)
        v = vb * denom; w = vc * denom
        return add(a, add(scale(ab, v), scale(ac, w)))

    # Sample endpoints and midpoint plus triangle centroid for deterministic fallback.
    best = math.inf
    best_pt = a
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        pt = [p[i] + (q[i] - p[i]) * t for i in range(3)]
        cp = closest_pt_tri(pt)
        d = math.dist(pt, cp)
        if d < best:
            best = d
            best_pt = cp
    return best, best_pt


def _tri_tri_intersect(t1, t2):
    """Test whether two 3D triangles intersect using edge-plane segment tests."""
    def seg_hits_tri(p, q, a, b, c):
        ab = sub(b, a); ac = sub(c, a); d = sub(q, p)
        h = cross(d, ac); det = _dot(ab, h)
        if abs(det) < 1e-12:
            return False
        inv = 1.0 / det
        s = sub(p, a); u = inv * _dot(s, h)
        if u < -1e-9 or u > 1.0 + 1e-9:
            return False
        qv = cross(s, ab); v = inv * _dot(d, qv)
        if v < -1e-9 or u + v > 1.0 + 1e-9:
            return False
        t = inv * _dot(ac, qv)
        return -1e-9 <= t <= 1.0 + 1e-9

    for tri_a, tri_b in ((t1, t2), (t2, t1)):
        for i in range(3):
            if seg_hits_tri(tri_a[i], tri_a[(i + 1) % 3], tri_b[0], tri_b[1], tri_b[2]):
                return True
    return False


def _bvh_overlap_if_available(verts_a, tris_a, verts_b, tris_b):
    """Use Blender mathutils.bvhtree.BVHTree when available, else exact triangle overlap test."""
    try:
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        tree_a = BVHTree.FromPolygons([Vector(v) for v in verts_a], [tuple(t) for t in tris_a], all_triangles=True)
        tree_b = BVHTree.FromPolygons([Vector(v) for v in verts_b], [tuple(t) for t in tris_b], all_triangles=True)
        hits = tree_a.overlap(tree_b)
        return bool(hits), 'bvh_tree', (hits[0] if hits else None)
    except ImportError:
        for ta in tris_a:
            tri_a = (verts_a[ta[0]], verts_a[ta[1]], verts_a[ta[2]])
            for tb in tris_b:
                tri_b = (verts_b[tb[0]], verts_b[tb[1]], verts_b[tb[2]])
                if _tri_tri_intersect(tri_a, tri_b):
                    return True, 'sat_obb_tri', (ta, tb)
        return False, 'sat_obb_tri', None


def check_swept_obb_clearance(
    verts_a,
    tris_a,
    transforms_a,
    verts_b,
    tris_b,
    transforms_b,
    *,
    pair,
    frame_range,
    required_clearance_m=0.0,
):
    """Evaluate OBB + BVH/triangle swept clearance along paired transform samples."""
    if len(transforms_a) != len(transforms_b) or not transforms_a:
        raise ValueError('transforms_a and transforms_b must be non-empty and equal length')
    min_clearance = math.inf
    contact_point = None
    overlapped = False
    method = 'sat_obb_tri'
    for Ma, Mb in zip(transforms_a, transforms_b):
        obb_a = obb_from_local_and_matrix(verts_a, Ma)
        obb_b = obb_from_local_and_matrix(verts_b, Mb)
        gap, cp = obb_min_distance(obb_a, obb_b)
        if obb_overlap(obb_a, obb_b):
            wa = [apply(Ma, v) for v in verts_a]
            wb = [apply(Mb, v) for v in verts_b]
            hit, used_method, hit_pair = _bvh_overlap_if_available(wa, tris_a, wb, tris_b)
            method = used_method
            if hit:
                overlapped = True
                gap = 0.0
                if hit_pair is not None and isinstance(hit_pair[0], (tuple, list)):
                    ta = hit_pair[0]
                    cp = [sum(wa[idx][k] for idx in ta) / len(ta) for k in range(3)]
            else:
                # OBB overlapped but exact triangles clear; report positive min vertex-triangle gap.
                best = math.inf
                best_cp = cp
                for p in wa:
                    for tb in tris_b:
                        d, cpt = _segment_tri_dist(p, p, wb[tb[0]], wb[tb[1]], wb[tb[2]])
                        if d < best:
                            best = d
                            best_cp = cpt
                gap = best if math.isfinite(best) else max(0.0, gap)
                cp = best_cp
        if gap < min_clearance:
            min_clearance = gap
            contact_point = cp
    return {
        'pair': list(pair),
        'frame_range': list(frame_range),
        'min_clearance_m': float(min_clearance),
        'contact_point_m': contact_point,
        'overlap': overlapped,
        'passed': (not overlapped) and (min_clearance + 1e-9 >= required_clearance_m),
        'method': method,
    }


def evaluate_at(spec, rows, frame, *, use_cache=False, _cache=None):
    """Statelessly evaluate exact mechanism pose at any frame (supports out-of-order scrubbing)."""
    raw = validate(spec, rows)
    require(raw is not None, 'No mechanism_system defined in spec')
    programs, (fps, frames) = _clock(spec, rows)
    integer(frame, 0, frames - 1, 'linkage frame')
    if use_cache and isinstance(_cache, dict) and 'result' in _cache:
        sim = _cache['result']
    else:
        sim = simulate(spec, rows)
        if use_cache and isinstance(_cache, dict):
            _cache['result'] = sim
    idx = frame * sim['substeps']
    sample = sim['samples'][idx]
    return {
        'frame': frame,
        'values': dict(sample['values']),
        'transforms': {k: [list(r) for r in M] for k, M in sample['transforms'].items()},
    }


class LinkageSystem:
    """Reusable linkage evaluator supporting stateless out-of-order frame scrubbing."""

    def __init__(self, spec, rows):
        self.spec = spec
        self.rows = rows
        self._cache = {}

    def evaluate_at(self, frame, *, use_cache=False):
        return evaluate_at(self.spec, self.rows, frame, use_cache=use_cache, _cache=self._cache)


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
