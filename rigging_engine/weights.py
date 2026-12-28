"""Skinning: authored-graph proximity recipes plus Blender binding and deformation audits.

``generate``/``recipe`` turn an explicit joint graph into reviewable weight rows.
``bind_weights`` skins a real mesh to a real armature (bone heat, geodesic voxel,
proximity or rigid mask), ``install_psd_corrective`` drives a pose-space shape and
``audit_deformation_volume`` measures what the joints actually do when bent.
The numeric solvers are NumPy/SciPy and run without Blender.
"""
import dataclasses
import math
import re

import numpy as np


def generate(vertices, bones, max_influences=4, power=2., epsilon=.001):
    v=np.asarray(vertices,float)
    if v.ndim!=2 or v.shape[1]!=3 or not 1<=len(v)<=300000 or not np.isfinite(v).all() or not 1<=len(bones)<=128 or type(max_influences) is not int or not 1<=max_influences<=8 or not 1<=power<=8 or not 0<epsilon<=1:raise ValueError('Invalid skinning parameters')
    names=[];segments=[]
    for b in bones:
        name=b['name'];a=np.asarray(b['head'],float);z=np.asarray(b['tail'],float);parent=b.get('parent')
        if not isinstance(name,str) or not name or name in names or parent is not None and parent not in names or a.shape!=(3,) or z.shape!=(3,) or not np.isfinite(np.r_[a,z]).all() or np.linalg.norm(z-a)<epsilon:raise ValueError('Invalid parent-first skeletal segment')
        names.append(name);segments.append((a,z))
    rows=[];k=min(max_influences,len(names))
    for start in range(0,len(v),4096):
        points=v[start:start+4096];ds=[]
        for a,z in segments:
            d=z-a;q=np.clip((points-a)@d/(d@d),0,1);ds.append(np.linalg.norm(points-a-q[:,None]*d,axis=1))
        dist=np.asarray(ds).T;ix=np.argsort(dist,axis=1,kind='stable')[:,:k];w=(np.take_along_axis(dist,ix,axis=1)+epsilon)**(-power);w/=w.sum(axis=1,keepdims=True)
        rows.extend([{names[j]:float(x) for j,x in zip(ii,ww)} for ii,ww in zip(ix,w)])
    return {'schema':'proximity-skin/v1','bones':bones,'weights':rows,'requires_review':True,'limits':'Distance-based weights from authored bones; inspect topology, joint bending, garment fit and weight leakage.'}


def recipe(doc, max_influences=4):
    """Build bone endpoints from named rest landmarks, with triangulated mesh validation."""
    v=np.asarray(doc['vertices'],float);f=np.asarray(doc['faces'])
    if f.ndim!=2 or f.shape[1]!=3 or not np.issubdtype(f.dtype,np.integer) or not 1<=len(f)<=600000 or f.min()<0 or f.max()>=len(v) or np.any(f[:,0]==f[:,1]) or np.any(f[:,1]==f[:,2]) or np.any(f[:,0]==f[:,2]):raise ValueError('Require indexed triangles')
    joints=doc['joints'];bones=[]
    for b in doc['bones']:
        if b['from'] not in joints or b['to'] not in joints:raise ValueError('Missing authored joint landmark')
        bones.append({**b,'head':joints[b['from']],'tail':joints[b['to']]})
    r=generate(v,bones,max_influences)
    if 'rigid_parts' in doc:
        parts=doc['rigid_parts'];names={b['name'] for b in bones}
        if not isinstance(parts,list) or len(parts)!=len(v) or any(not isinstance(n,str) or n not in names for n in parts):raise ValueError('Invalid rigid part assignment')
        if any(len({parts[int(i)] for i in face})!=1 for face in f):raise ValueError('Rigid part triangle spans multiple bones')
        r['weights']=[{n:1.} for n in parts];r['schema']='rigid-segment-skin/v1';r['limits']='Explicit rigid part skinning; review joints and segment clearance.'
    if np.any(np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)<1e-12):raise ValueError('Degenerate triangle')
    return {**r,'vertices':v.tolist(),'faces':f.tolist()}


# ---------------------------------------------------------------------------
# Solvers (vertices and bone segments in one common space, metres)
# ---------------------------------------------------------------------------

METHODS = ('bone_heat', 'geodesic_voxel', 'proximity', 'rigid_mask')
TWIST_RE = re.compile(r'^DEF_(?P<parent>.+)_twist_(?P<index>\d\d)$')


def segment_distances(points, segments):
    """(n, bones) distance from each point to each bone segment."""
    out = np.empty((len(points), len(segments)))
    for j, (a, b) in enumerate(segments):
        d = b - a
        t = np.clip((points - a) @ d / max(float(d @ d), 1e-18), 0, 1)
        out[:, j] = np.linalg.norm(points - a - t[:, None] * d, axis=1)
    return out


def mesh_edges(faces):
    """Unique undirected edges of polygon faces."""
    pairs = {(min(a, b), max(a, b)) for f in faces for a, b in zip(f, [*f[1:], f[0]])}
    return np.array(sorted(pairs), np.int64).reshape(-1, 2)


def _triangles(faces):
    return np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)], np.int64).reshape(-1, 3)


def components(count, edges):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(count, count))
    return connected_components(graph, directed=False)[1]


def proximity_weights(vertices, segments, power=4.0, epsilon=1e-4):
    w = (segment_distances(vertices, segments) + epsilon) ** -power
    return w / w.sum(axis=1, keepdims=True)


def heat_weights(vertices, faces, segments, heat=1.0):
    """Bone-heat diffusion (Baran & Popovic 2007): ``(L + A H) w = A H p``.

    ``L`` is the cotangent Laplacian with negative cotangents clamped, so weights
    stay non-negative; ``A`` lumped vertex area; ``H = heat / d^2`` to the nearest bone.
    """
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.linalg import splu

    n = len(vertices)
    tris = _triangles(faces)
    if not len(tris):
        raise ValueError('bone_heat needs a surface with faces')
    rows, cols, vals = [], [], []
    area = np.zeros(n)
    p = vertices[tris]
    double_area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    safe = np.maximum(double_area, 1e-14)
    for k in range(3):
        i, j = tris[:, (k + 1) % 3], tris[:, (k + 2) % 3]
        u, v = vertices[i] - vertices[tris[:, k]], vertices[j] - vertices[tris[:, k]]
        cot = np.clip(np.einsum('ij,ij->i', u, v) / safe, 0, 1e4) * 0.5
        rows += [i, j, i, j]
        cols += [j, i, i, j]
        vals += [-cot, -cot, cot, cot]
        np.add.at(area, tris[:, k], double_area / 6)
    L = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n)).tocsr()
    dist = segment_distances(vertices, segments)
    nearest = dist.min(axis=1)
    sources = (dist <= nearest[:, None] * 1.001 + 1e-9).astype(float)
    sources /= sources.sum(axis=1, keepdims=True)
    h = np.maximum(area, 1e-12) * heat / np.maximum(nearest, 1e-4) ** 2
    lu = splu((L + diags(h)).tocsc())
    w = np.clip(lu.solve(sources * h[:, None]), 0, None)
    return w / w.sum(axis=1, keepdims=True)


def geodesic_voxel_weights(vertices, faces, segments, resolution=64, power=4.0):
    """Inverse distance measured *through the solid*, so an arm never grabs the ribs."""
    from scipy import ndimage
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    from scipy.spatial import cKDTree

    if not 16 <= resolution <= 192:
        raise ValueError('voxel resolution must be 16..192')
    lo, hi = vertices.min(0), vertices.max(0)
    h = float((hi - lo).max()) / resolution
    if h <= 0:
        raise ValueError('Degenerate mesh extent')
    lo = lo - 2 * h
    shape = tuple(int(x) for x in np.ceil((hi + 2 * h - lo) / h).astype(int) + 1)
    surface = np.zeros(shape, bool)
    for a, b, c in vertices[_triangles(faces)]:
        steps = int(math.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b)) / (h * 0.5))) + 1
        u, v = np.meshgrid(np.arange(steps + 1) / steps, np.arange(steps + 1) / steps)
        keep = u + v <= 1 + 1e-9
        pts = a + u[keep][:, None] * (b - a) + v[keep][:, None] * (c - a)
        surface[tuple(np.floor((pts - lo) / h).astype(int).T)] = True
    outside, _ = ndimage.label(~surface)
    solid = surface | ((outside != 0) & (outside != outside[0, 0, 0]))
    cells = np.argwhere(solid)
    index = np.full(shape, -1, np.int64)
    index[tuple(cells.T)] = np.arange(len(cells))
    rows, cols, vals = [], [], []
    offsets = [o for o in np.ndindex(3, 3, 3) if (o[0] - 1, o[1] - 1, o[2] - 1) > (0, 0, 0)]
    for o in offsets:
        step = np.array(o) - 1
        other = cells + step
        keep = ((other >= 0) & (other < np.array(shape))).all(axis=1)
        j = index[tuple(other[keep].T)]
        i = np.arange(len(cells))[keep][j >= 0]
        j = j[j >= 0]
        rows.append(i)
        cols.append(j)
        vals.append(np.full(len(i), h * float(np.linalg.norm(step))))
    graph = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                       shape=(len(cells), len(cells))).tocsr()
    tree = cKDTree(lo + (cells + 0.5) * h)
    vertex_cell = tree.query(vertices)[1]
    dist = np.empty((len(vertices), len(segments)))
    for j, (a, b) in enumerate(segments):
        count = max(2, int(np.linalg.norm(b - a) / h) + 2)
        samples = a + np.linspace(0, 1, count)[:, None] * (b - a)
        gap, seeds = tree.query(samples)
        seeds = np.unique(seeds)
        field = dijkstra(graph, directed=False, indices=seeds, min_only=True)
        dist[:, j] = field[vertex_cell] + float(gap.min())
    # Islands no bone can reach through the solid fall back to straight-line distance.
    lost = ~np.isfinite(dist).any(axis=1)
    if lost.any():
        dist[lost] = segment_distances(vertices[lost], segments)
    w = np.where(np.isfinite(dist), (np.maximum(dist, 0) + h) ** -power, 0.0)
    return w / w.sum(axis=1, keepdims=True)


def rigid_mask_weights(vertices, faces, segments, bone_names, part_ids=None, rigid_parts=None):
    """One bone per part (or per connected island): armour, machinery, puppets."""
    n = len(vertices)
    w = np.zeros((n, len(segments)))
    if part_ids is not None and rigid_parts:
        missing = sorted({p for p in part_ids} - set(rigid_parts))
        unknown = sorted(set(rigid_parts.values()) - set(bone_names))
        if missing or unknown:
            raise ValueError(f'rigid_parts: unassigned parts {missing}; unknown bones {unknown}')
        for i, part in enumerate(part_ids):
            w[i, bone_names.index(rigid_parts[part])] = 1
        return w
    labels = components(n, mesh_edges(faces))
    dist = segment_distances(vertices, segments)
    for label in np.unique(labels):
        ids = np.flatnonzero(labels == label)
        w[ids, int(dist[ids].mean(axis=0).argmin())] = 1
    return w


def smooth_weights(w, edges, iterations, part_ids=None, strength=0.5):
    """Laplacian smoothing that never crosses a part boundary or a mesh gap."""
    from scipy.sparse import coo_matrix

    if iterations <= 0 or not len(edges):
        return w
    if part_ids is not None:
        parts = np.asarray(part_ids, dtype=object)
        edges = edges[parts[edges[:, 0]] == parts[edges[:, 1]]]
    n = len(w)
    i, j = np.r_[edges[:, 0], edges[:, 1]], np.r_[edges[:, 1], edges[:, 0]]
    A = coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n)).tocsr()
    degree = np.asarray(A.sum(axis=1)).ravel()
    for _ in range(iterations):
        mean = (A @ w) / np.maximum(degree, 1)[:, None]
        w = np.where(degree[:, None] > 0, (1 - strength) * w + strength * mean, w)
    return w / w.sum(axis=1, keepdims=True)


def widen_joints(w, vertices, bone_names, segments, parents, blend):
    """Ramp weight between each connected parent/child pair over ``blend`` limb radii.

    A bend of angle ``a`` over a ramp of half-width ``H`` compresses the inner
    crease to ``1 - r*a/(2H)``; diffusion alone leaves ``H`` near one radius,
    which pinches beyond about 60 degrees.
    """
    if blend <= 0 or not parents:
        return w
    w = w.copy()
    for child, parent in parents.items():
        c, p = bone_names.index(child), bone_names.index(parent)
        (pa, pb), (ca, cb) = segments[p], segments[c]
        lp, lc = np.linalg.norm(pb - pa), np.linalg.norm(cb - ca)
        if np.linalg.norm(ca - pb) > 0.05 * min(lp, lc):
            continue  # offset attachments (shoulders off the chest) keep their solved falloff
        axis = (pb - pa) / lp + (cb - ca) / lc
        if np.linalg.norm(axis) < 0.5:
            continue
        axis /= np.linalg.norm(axis)
        along = (vertices - ca) @ axis
        radial = np.linalg.norm(vertices - ca - along[:, None] * axis, axis=1)
        total = w[:, p] + w[:, c]
        near = (total > 0.5) & (np.abs(along) < 0.25 * min(lp, lc))
        if not near.any():
            continue
        half = min(blend * float(np.median(radial[near])), 0.45 * min(lp, lc))
        if half <= 0:
            continue
        x = along / half
        # Linear ramp with rounded ends (C1), flat beyond +-1.25.
        k = 0.25
        x = np.where(np.abs(x) < 1 - k, x, np.sign(x) * np.minimum(
            1.0, 1 - np.maximum(1 + k - np.abs(x), 0) ** 2 / (4 * k)))
        share = (x + 1) / 2
        owned = (total > 0.5) & (np.abs(along) < 1.25 * half) & (radial < 3 * half)
        w[owned, c] = total[owned] * share[owned]
        w[owned, p] = total[owned] * (1 - share[owned])
    return w


def redistribute_twist(w, vertices, bone_names, segments, twists):
    """Move each twisting bone's weight onto its helpers by position along the bone.

    ``twists`` maps a parent bone name to its helper names, ordered head to tail.
    A vertex a fraction ``t`` along the bone ends up with twist share ``t``.
    """
    if not twists:
        return w, bone_names
    names = list(bone_names)
    extra = [t for helpers in twists.values() for t in helpers]
    w = np.hstack([w, np.zeros((len(w), len(extra)))])
    names += extra
    for parent, helpers in twists.items():
        j = names.index(parent)
        a, b = segments[j]
        d = b - a
        nodes = [j] + [names.index(t) for t in helpers]
        x = np.clip((vertices - a) @ d / float(d @ d), 0, 1) * len(helpers)
        low = np.minimum(x.astype(int), len(helpers) - 1)
        frac = x - low
        total = w[:, j].copy()
        w[:, j] = 0
        for k in range(len(helpers)):
            mask = low == k
            w[mask, nodes[k]] += total[mask] * (1 - frac[mask])
            w[mask, nodes[k + 1]] += total[mask] * frac[mask]
    return w, names


def limit_influences(w, max_influences=4, floor=1e-4):
    """Keep the strongest ``max_influences`` per vertex and renormalize to exactly one."""
    if w.shape[1] > max_influences:
        drop = np.argsort(-w, axis=1, kind='stable')[:, max_influences:]
        np.put_along_axis(w, drop, 0.0, axis=1)
    w = np.where((w < floor) & (w < w.max(axis=1, keepdims=True)), 0.0, w)
    return w / w.sum(axis=1, keepdims=True)


def compute_weights(vertices, faces, bones, *, method='bone_heat', max_influences=4, smooth_iters=3,
                    part_ids=None, rigid_parts=None, voxel_resolution=64, twists=None, parents=None,
                    joint_blend=2.4):
    """``(matrix (n, m), bone_names)`` for ``bones`` = ``[(name, head, tail), ...]``."""
    vertices = np.asarray(vertices, float)
    if method not in METHODS:
        raise ValueError(f'method must be one of {METHODS}')
    if vertices.ndim != 2 or vertices.shape[1] != 3 or not 1 <= len(vertices) <= 300000 \
            or not np.isfinite(vertices).all() or not bones:
        raise ValueError('Invalid skinning geometry or no deform bones')
    if type(max_influences) is not int or not 1 <= max_influences <= 8 \
            or type(smooth_iters) is not int or not 0 <= smooth_iters <= 50:
        raise ValueError('max_influences is 1..8 and smooth_iters 0..50')
    if part_ids is not None and len(part_ids) != len(vertices):
        raise ValueError('One part id per vertex required')
    names = [b[0] for b in bones]
    segments = [(np.asarray(b[1], float), np.asarray(b[2], float)) for b in bones]
    if method == 'rigid_mask':
        return rigid_mask_weights(vertices, faces, segments, names, part_ids, rigid_parts), names
    if method == 'proximity':
        w = proximity_weights(vertices, segments)
    elif method == 'bone_heat':
        w = heat_weights(vertices, faces, segments)
    else:
        w = geodesic_voxel_weights(vertices, faces, segments, voxel_resolution)
    w = smooth_weights(w, mesh_edges(faces), smooth_iters, part_ids)
    w = widen_joints(w, vertices, names, segments, parents or {}, joint_blend)
    w, names = redistribute_twist(w, vertices, names, segments, twists or {})
    return limit_influences(w, max_influences), names


# ---------------------------------------------------------------------------
# Blender
# ---------------------------------------------------------------------------

def _part_ids(mesh_obj, subject_graph, part_ids):
    if part_ids is None:
        groups = {g.index: g.name[5:] for g in mesh_obj.vertex_groups if g.name.startswith('part:')}
        if groups:
            part_ids = []
            for v in mesh_obj.data.vertices:
                found = [(g.weight, groups[g.group]) for g in v.groups if g.group in groups and g.weight > 0]
                part_ids.append(max(found)[1] if found else None)
        elif mesh_obj.get('studio_part_id'):
            part_ids = [str(mesh_obj['studio_part_id'])] * len(mesh_obj.data.vertices)
    if subject_graph is None:
        return part_ids
    doc = subject_graph if isinstance(subject_graph, dict) else subject_graph.to_dict()
    known = {n['part_id'] for n in doc['nodes']}
    if part_ids is None:
        raise ValueError('A SubjectGraph was given but the mesh has no part ids '
                         '(part_ids, "part:<id>" vertex groups or studio_part_id)')
    unknown = sorted({str(p) for p in part_ids if p not in known})
    if unknown:
        raise ValueError(f'Mesh parts absent from the SubjectGraph: {unknown[:6]}')
    return part_ids


def bind_weights(arm_obj, mesh_obj, *, method='bone_heat', subject_graph=None, max_influences=4, smooth_iters=3,
                 part_ids=None, rigid_parts=None, voxel_resolution=64, joint_blend=2.4):
    """Skin ``mesh_obj`` to the deform bones of ``arm_obj`` (rest pose) with volume preservation.

    Writes vertex groups and an Armature modifier; returns a measured report.
    """
    from mathutils import Matrix

    mesh = mesh_obj.data
    world = np.array(mesh_obj.matrix_world)
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get('co', co)
    vertices = co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    faces = [list(p.vertices) for p in mesh.polygons]
    to_world = arm_obj.matrix_world
    deform = [b for b in arm_obj.data.bones if b.use_deform]
    twists = {}
    for b in deform:
        match = TWIST_RE.match(b.name)
        if match and b.parent is not None and b.parent.name == 'DEF_' + match['parent']:
            twists.setdefault(b.parent.name, []).append(b.name)
    helpers = {n for row in twists.values() for n in row}
    bones = [(b.name, tuple(to_world @ b.head_local), tuple(to_world @ b.tail_local))
             for b in deform if b.name not in helpers]
    parts = _part_ids(mesh_obj, subject_graph, part_ids)
    w, names = compute_weights(vertices, faces, bones, method=method, max_influences=max_influences,
                               smooth_iters=smooth_iters, part_ids=parts, rigid_parts=rigid_parts,
                               voxel_resolution=voxel_resolution,
                               twists={k: sorted(v) for k, v in twists.items()}, joint_blend=joint_blend,
                               parents={b.name: b.parent.name for b in deform
                                        if b.name not in helpers and b.parent is not None
                                        and b.parent.use_deform and b.parent.name not in helpers})
    for b in deform:
        group = mesh_obj.vertex_groups.get(b.name)
        if group is not None:
            mesh_obj.vertex_groups.remove(group)
    groups = {}
    used = 0
    worst = 0.0
    for i, row in enumerate(w):
        ids = np.flatnonzero(row)
        values = row[ids].astype(np.float32)
        top = int(values.argmax())
        values[top] = np.float32(1) - (values.sum(dtype=np.float32) - values[top])
        used = max(used, len(ids))
        worst = max(worst, abs(float(values.sum(dtype=np.float64)) - 1))
        for j, value in zip(ids, values):
            name = names[int(j)]
            if name not in groups:
                groups[name] = mesh_obj.vertex_groups.new(name=name)
            groups[name].add([i], float(value), 'REPLACE')
    modifier = next((m for m in mesh_obj.modifiers if m.type == 'ARMATURE'), None)
    if modifier is None:
        modifier = mesh_obj.modifiers.new('Armature', 'ARMATURE')
    modifier.object = arm_obj
    modifier.use_deform_preserve_volume = True
    if mesh_obj.parent is not arm_obj:
        keep = Matrix(mesh_obj.matrix_world)
        mesh_obj.parent = arm_obj
        mesh_obj.matrix_parent_inverse = arm_obj.matrix_world.inverted()
        mesh_obj.matrix_basis = keep
    mesh.update()
    return {'method': method, 'vertices': len(w), 'bones_used': len(groups), 'max_influences': used,
            'max_weight_sum_error': worst, 'smooth_iters': 0 if method == 'rigid_mask' else smooth_iters,
            'part_confined': parts is not None, 'requires_review': True}


def install_psd_corrective(mesh_obj, arm_obj, joint_name, axis, angle_deg, target_shape_deltas, *, name=None):
    """A shape key that fades in as ``joint_name`` swings ``angle_deg`` about ``axis``.

    ``target_shape_deltas`` is ``{vertex_index: (dx, dy, dz)}`` or an ``(n, 3)``
    array in object space. The driver reads the swing part of the joint rotation,
    so twisting the limb does not trigger it.
    """
    if axis not in ('X', 'Z'):
        raise ValueError('PSD swing axis must be X or Z (Y is twist)')
    if joint_name not in arm_obj.pose.bones or not math.isfinite(angle_deg) or not 1 <= abs(angle_deg) <= 180:
        raise ValueError('Unknown joint or corrective angle outside 1..180 degrees')
    count = len(mesh_obj.data.vertices)
    if isinstance(target_shape_deltas, dict):
        deltas = target_shape_deltas
    else:
        array = np.asarray(target_shape_deltas, float)
        if array.shape != (count, 3):
            raise ValueError('Corrective delta array must be (vertices, 3)')
        deltas = {i: row for i, row in enumerate(array) if np.any(row)}
    if not deltas or any(not 0 <= int(i) < count or len(d) != 3 or not all(math.isfinite(x) for x in d)
                         for i, d in deltas.items()):
        raise ValueError('Invalid corrective deltas')
    label = name or f'PSD_{joint_name}_{axis}{int(round(angle_deg)):+d}'[:63]
    if mesh_obj.data.shape_keys is None:
        mesh_obj.shape_key_add(name='Basis', from_mix=False)
    keys = mesh_obj.data.shape_keys.key_blocks
    if label in keys:
        raise ValueError('Corrective already installed: ' + label)
    key = mesh_obj.shape_key_add(name=label, from_mix=False)
    for i, d in deltas.items():
        point = key.data[int(i)].co
        key.data[int(i)].co = (point[0] + float(d[0]), point[1] + float(d[1]), point[2] + float(d[2]))
    driver = key.driver_add('value').driver
    driver.type = 'SCRIPTED'
    variable = driver.variables.new()
    variable.name = 'swing'
    variable.type = 'TRANSFORMS'
    target = variable.targets[0]
    target.id = arm_obj
    target.bone_target = joint_name
    target.transform_type = 'ROT_' + axis
    target.rotation_mode = 'SWING_TWIST_Y'
    target.transform_space = 'LOCAL_SPACE'
    driver.expression = f'min(max(swing*{1 / math.radians(angle_deg):.9f},0),1)'
    return label


# ---------------------------------------------------------------------------
# Deformation audit
# ---------------------------------------------------------------------------

def section_loops(points, faces_tri, origin, normal):
    """Closed plane sections of a triangle mesh: ``[(area, centroid, vertex_ids), ...]``."""
    side = (points - origin) @ normal
    side = np.where(np.abs(side) < 1e-9, 1e-9, side)
    tris = faces_tri[(side[faces_tri] > 0).any(axis=1) & (side[faces_tri] < 0).any(axis=1)]
    nodes, segments = {}, []
    for tri in tris:
        ends = []
        for a, b in zip(tri, np.roll(tri, -1)):
            if (side[a] > 0) != (side[b] > 0):
                edge = (int(min(a, b)), int(max(a, b)))
                t = side[edge[0]] / (side[edge[0]] - side[edge[1]])
                nodes[edge] = points[edge[0]] + t * (points[edge[1]] - points[edge[0]])
                ends.append((edge, side[a] > 0))
        if len(ends) == 2:
            # Orient every segment from the edge leaving the positive side, so loops sum coherently.
            first, second = sorted(ends, key=lambda e: not e[1])
            segments.append((first[0], second[0]))
    parent = {k: k for k in nodes}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for a, b in segments:
        parent[find(a)] = find(b)
    loops = {}
    for a, b in segments:
        loops.setdefault(find(a), []).append((a, b))
    out = []
    for rows in loops.values():
        centre = np.mean([nodes[a] for a, _ in rows], axis=0)
        vector = sum(np.cross(nodes[a] - centre, nodes[b] - centre) for a, b in rows)
        ids = sorted({v for a, b in rows for v in (*a, *b)})
        out.append((abs(float(vector @ normal)) * 0.5, centre, ids))
    return out


@dataclasses.dataclass
class VolumeAuditReport:
    rows: list
    weight_sum_error: float
    failures: list

    @property
    def ok(self):
        return not self.failures

    def to_dict(self):
        return {'schema': 'volume-audit/v1', 'ok': self.ok, **dataclasses.asdict(self)}


def audit_deformation_volume(mesh_obj, arm_obj, test_joints, angles_deg=(0, 45, 90, 120), *,
                             area_range=(0.72, 1.35), stretch_range=(0.45, 2.2), weight_tol=1e-3):
    """Bend (or twist) each joint and measure the deformed mesh.

    ``test_joints`` are bone names (flexed about local X) or ``(bone, axis)``
    pairs. For each angle the cross-section at the joint's bisector plane, the
    edge stretch near the joint and folded-through face pairs are checked
    against the rest pose. Pose and constraint states are restored afterwards.
    """
    import bpy
    from mathutils import Quaternion, Vector

    mesh = mesh_obj.data
    polygons = [list(p.vertices) for p in mesh.polygons]
    triangles = _triangles(polygons)
    edges = mesh_edges(polygons)
    edge_faces = {}
    for f, poly in enumerate(polygons):
        for a, b in zip(poly, [*poly[1:], poly[0]]):
            edge_faces.setdefault((min(a, b), max(a, b)), []).append(f)
    pairs = np.array([v for v in edge_faces.values() if len(v) == 2], np.int64).reshape(-1, 2)
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    group_names = {g.index: g.name for g in mesh_obj.vertex_groups}
    weights = [{group_names[g.group]: g.weight for g in v.groups if group_names.get(g.group) in deform}
               for v in mesh.vertices]
    sum_error = max(abs(sum(w.values()) - 1) for w in weights)
    saved_pose = {b.name: (b.matrix_basis.copy(), b.rotation_mode) for b in arm_obj.pose.bones}
    muted = [(c, c.mute) for b in arm_obj.pose.bones for c in b.constraints]
    old_position = arm_obj.data.pose_position

    def evaluated():
        arm_obj.update_tag()
        bpy.context.view_layer.update()
        ev = mesh_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        temp = ev.to_mesh()
        try:
            if len(temp.vertices) != len(mesh.vertices):
                raise ValueError('Audit needs a topology-preserving modifier stack')
            matrix = np.array(ev.matrix_world)
            co = np.array([v.co for v in temp.vertices])
        finally:
            ev.to_mesh_clear()
        return co @ matrix[:3, :3].T + matrix[:3, 3]

    def normals(points):
        out = np.zeros((len(polygons), 3))
        for i, poly in enumerate(polygons):
            p = points[poly]
            out[i] = np.cross(p, np.roll(p, -1, axis=0)).sum(axis=0)
        return out / np.maximum(np.linalg.norm(out, axis=1), 1e-12)[:, None]

    def section(points, joint, normal, owned):
        loops = section_loops(points, triangles, joint, normal)
        mine = [row for row in loops if owned[row[2]].mean() > 0.5]
        return min(mine, key=lambda row: np.linalg.norm(row[1] - joint))[0] if mine else 0.0

    rows, failures = [], []
    try:
        for constraint, _ in muted:
            constraint.mute = True
        for b in arm_obj.pose.bones:
            b.matrix_basis.identity()
        arm_obj.data.pose_position = 'REST'
        rest = evaluated()
        rest_normals = normals(rest)
        arm_obj.data.pose_position = 'POSE'
        rest_length = np.linalg.norm(rest[edges[:, 0]] - rest[edges[:, 1]], axis=1)
        for spec in test_joints:
            name, axis = (spec, 'X') if isinstance(spec, str) else spec
            bone = arm_obj.pose.bones.get(name)
            if bone is None or bone.parent is None:
                raise ValueError('Audit joint needs a bone with a parent: ' + name)
            family = {name, bone.parent.name}
            family |= {n for n in deform for f in (name, bone.parent.name) if n.startswith(f + '_twist_')}
            owned = np.array([sum(w for n, w in row.items() if n in family) > 0.5 for row in weights])
            if not owned.any():
                raise ValueError('No geometry is weighted to joint ' + name)
            joint = np.array(arm_obj.matrix_world @ bone.bone.head_local)
            reach = 0.6 * min(bone.bone.length, bone.parent.bone.length)
            near = owned[edges].all(axis=1) & (rest_length > 1e-7) \
                & (np.linalg.norm((rest[edges[:, 0]] + rest[edges[:, 1]]) / 2 - joint, axis=1) < reach)
            touching = owned[np.array([p[0] for p in polygons])]
            adjacent = pairs[touching[pairs].all(axis=1)] if len(pairs) else pairs
            base_area = None
            for angle in (0, *[a for a in angles_deg if a != 0]):
                bone.rotation_mode = 'QUATERNION'
                unit = Vector([1.0 if a == axis else 0.0 for a in 'XYZ'])
                bone.rotation_quaternion = Quaternion(unit, math.radians(angle))
                points = evaluated()
                posed = arm_obj.matrix_world
                d_parent = (posed.to_3x3() @ (bone.parent.tail - bone.parent.head)).normalized()
                d_child = (posed.to_3x3() @ (bone.tail - bone.head)).normalized()
                bisector = d_parent + d_child
                bisector = np.array(bisector.normalized() if bisector.length > 1e-6 else d_parent)
                centre = np.array(posed @ bone.head)
                area = section(points, centre, bisector, owned)
                if base_area is None:
                    base_area = area
                    if base_area <= 0:
                        raise ValueError(f'Joint {name}: no closed cross-section at the bisector plane')
                stretch = np.linalg.norm(points[edges[near, 0]] - points[edges[near, 1]], axis=1) / rest_length[near]
                now = normals(points)
                folded = 0
                if len(adjacent):
                    i, j = adjacent[:, 0], adjacent[:, 1]
                    folded = int(((np.einsum('ij,ij->i', rest_normals[i], rest_normals[j]) > 0.3)
                                  & (np.einsum('ij,ij->i', now[i], now[j]) < -0.3)).sum())
                row = {'joint': name, 'axis': axis, 'angle_deg': angle, 'area_ratio': round(area / base_area, 4),
                       'max_stretch': round(float(stretch.max()), 4) if len(stretch) else 1.0,
                       'min_stretch': round(float(stretch.min()), 4) if len(stretch) else 1.0,
                       'inverted_folds': folded}
                problems = []
                if not area_range[0] <= row['area_ratio'] <= area_range[1]:
                    problems.append('area')
                if row['max_stretch'] > stretch_range[1] or row['min_stretch'] < stretch_range[0]:
                    problems.append('stretch')
                if folded:
                    problems.append('fold')
                row['problems'] = problems
                rows.append(row)
                if problems:
                    failures.append(f"{name} {axis}{angle}: {', '.join(problems)}")
                bone.matrix_basis.identity()
    finally:
        for constraint, state in muted:
            constraint.mute = state
        for b in arm_obj.pose.bones:
            b.matrix_basis, b.rotation_mode = saved_pose[b.name][0], saved_pose[b.name][1]
        arm_obj.data.pose_position = old_position
        arm_obj.update_tag()
        bpy.context.view_layer.update()
    if sum_error > weight_tol:
        failures.append(f'weight sum error {sum_error:.2e}')
    return VolumeAuditReport(rows, float(sum_error), failures)
