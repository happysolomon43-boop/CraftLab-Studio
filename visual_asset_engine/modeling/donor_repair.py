"""Geometry core for local donor-mesh repair (P05.4). Pure NumPy, no Blender.

Welded topology map, geodesic edit zones, seam-locked Taubin smoothing, custom
normal rotation and a local-global ARAP fit. Donor intake lives in
`external_library.intake_donor`.
"""
import heapq
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class IndexedTopologyMap:
    """Weld split corners by position while keeping the way back to each of them."""

    weld_of: np.ndarray    # source vertex -> welded id
    positions: np.ndarray  # welded id -> position of its first source vertex
    edges: np.ndarray      # unique welded edges (E, 2)

    @classmethod
    def build(cls, vertices, faces, eps_ratio=1e-6):
        v = np.asarray(vertices, dtype=float)
        if v.ndim != 2 or v.shape[1] != 3 or not len(v) or not np.isfinite(v).all():
            raise ValueError('vertices must be a finite (N, 3) array')
        eps = eps_ratio * float(np.linalg.norm(v.max(0) - v.min(0))) or eps_ratio
        cells, weld_of, reps = {}, np.empty(len(v), dtype=int), []
        for i, p in enumerate(v):
            key = tuple(np.floor(p / eps).astype(np.int64))
            found = None
            # Neighbour cells: coincident points can straddle a cell boundary.
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                            if found is None and np.linalg.norm(p - v[reps[j]]) <= eps:
                                found = j
            if found is None:
                found = len(reps)
                reps.append(i)
                cells.setdefault(key, []).append(found)
            weld_of[i] = found
        edges = set()
        for face in faces:
            if len(face) < 3 or any(not 0 <= i < len(v) for i in face):
                raise ValueError('invalid face')
            ids = [int(weld_of[i]) for i in face]
            for a, b in zip(ids, ids[1:] + ids[:1]):
                if a != b:
                    edges.add((min(a, b), max(a, b)))
        return cls(weld_of, v[reps].copy(), np.array(sorted(edges), dtype=int).reshape(-1, 2))

    def adjacency(self):
        out = [[] for _ in self.positions]
        for a, b in self.edges:
            out[a].append(int(b))
            out[b].append(int(a))
        return out

    def expand(self, original, welded_before, welded_after, alpha):
        """Apply welded displacements to split vertices; alpha==0 stays bit-exact."""
        out = np.array(original, dtype=float, copy=True)
        move = (alpha[:, None] * (welded_after - welded_before))[self.weld_of]
        changed = alpha[self.weld_of] > 0
        out[changed] += move[changed]
        return out


def zone_weights(topology, seeds, core_radius, feather_width):
    """Edge-path geodesic weights: 1 in the core, smoothstep feather, 0 outside."""
    if core_radius < 0 or feather_width <= 0:
        raise ValueError('core_radius must be >= 0 and feather_width > 0')
    distance = np.full(len(topology.positions), np.inf)
    queue = []
    for seed in seeds:
        if not 0 <= seed < len(topology.weld_of):
            raise ValueError('seed outside mesh')
        node = int(topology.weld_of[seed])
        distance[node] = 0.0
        queue.append((0.0, node))
    if not queue:
        raise ValueError('at least one seed is required')
    heapq.heapify(queue)
    adjacency, p = topology.adjacency(), topology.positions
    limit = core_radius + feather_width
    while queue:
        d, a = heapq.heappop(queue)
        if d > distance[a]:
            continue
        for b in adjacency[a]:
            nd = d + float(np.linalg.norm(p[a] - p[b]))
            if nd < distance[b] and nd < limit:
                distance[b] = nd
                heapq.heappush(queue, (nd, b))
    x = np.clip((limit - distance) / feather_width, 0.0, 1.0)
    alpha = x * x * (3 - 2 * x)
    alpha[distance <= core_radius] = 1.0
    return alpha


def taubin_smooth(vertices, faces, seeds, core_radius, feather_width, iterations=10,
                  lam=0.5, mu=-0.53):
    """Smooth inside the zone only; open-boundary vertices are pinned."""
    if not 1 <= iterations <= 100 or not 0 < lam < 1 or not mu < -lam:
        raise ValueError('invalid Taubin parameters')
    topology = IndexedTopologyMap.build(vertices, faces)
    alpha = zone_weights(topology, seeds, core_radius, feather_width)
    use = {}
    for face in faces:
        ids = [int(topology.weld_of[i]) for i in face]
        for a, b in zip(ids, ids[1:] + ids[:1]):
            key = (min(a, b), max(a, b))
            use[key] = use.get(key, 0) + 1
    for (a, b), n in use.items():
        if n == 1:
            alpha[a] = alpha[b] = 0.0
    before = topology.positions
    current = before.copy()
    a, b = topology.edges[:, 0], topology.edges[:, 1]
    degree = np.zeros(len(current))
    np.add.at(degree, topology.edges.ravel(), 1)
    for _ in range(iterations):
        for factor in (lam, mu):
            total = np.zeros_like(current)
            np.add.at(total, a, current[b])
            np.add.at(total, b, current[a])
            delta = np.where(degree[:, None] > 0, total / np.maximum(degree, 1)[:, None] - current, 0)
            current = current + factor * alpha[:, None] * delta
    # alpha already gated each step, so expand with a binary mask to avoid attenuating twice.
    result = topology.expand(vertices, before, current, (alpha > 0).astype(float))
    return result, alpha[topology.weld_of]


def _vertex_normals(points, faces):
    normals = np.zeros_like(points)
    for face in faces:
        p = points[list(face)]
        n = np.cross(p, np.roll(p, -1, axis=0)).sum(0)      # Newell: area weighted
        normals[list(face)] += n
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)


def rotate_normals(before, after, faces, corner_normals):
    """Carry authored split normals through a deformation.

    Each welded vertex gets the shortest rotation between its old and new surface
    normal, applied to every corner there, so hard and soft edges survive.
    Corners whose surface normal did not change are returned bit-exact.
    """
    topology = IndexedTopologyMap.build(before, faces)
    welded = [[int(topology.weld_of[i]) for i in face] for face in faces]
    moved = np.asarray(after, float)
    reps = np.zeros_like(topology.positions)
    reps[topology.weld_of] = moved
    old, new = _vertex_normals(topology.positions, welded), _vertex_normals(reps, welded)
    corners = np.array([v for face in welded for v in face])
    out = np.array(corner_normals, dtype=float, copy=True)
    if out.shape != (len(corners), 3):
        raise ValueError('one normal per face corner is required')
    a, b = old[corners], new[corners]
    axis = np.cross(a, b)
    cos = np.clip(np.sum(a * b, axis=1), -1, 1)
    changed = (np.abs(axis).max(1) > 1e-12) & (cos > -0.999999)
    n, k, c = out[changed], axis[changed], cos[changed][:, None]
    # Rodrigues with an unnormalised axis of length sin(angle).
    out[changed] = n * c + np.cross(k, n) + k * np.sum(k * n, axis=1, keepdims=True) / (1 + c)
    return out


def arap_deform(vertices, faces, handles, core_radius, feather_width, iterations=3, solver_steps=200):
    """As-rigid-as-possible fit of the zone around `handles` ({vertex: target}).

    Local step: best rotation per vertex neighbourhood. Global step: conjugate
    gradient on the graph Laplacian. Vertices outside the zone stay bit-exact.
    """
    if not handles or not 1 <= iterations <= 50:
        raise ValueError('arap needs handles and 1..50 iterations')
    topology = IndexedTopologyMap.build(vertices, faces)
    alpha = zone_weights(topology, list(handles), core_radius, feather_width)
    rest = topology.positions
    fixed = alpha == 0
    current = rest.copy()
    for index, target in handles.items():
        node = int(topology.weld_of[index])
        current[node] = np.asarray(target, float)
        fixed[node] = True
    if not np.isfinite(current).all():
        raise ValueError('handle targets must be finite')
    free = ~fixed
    i = np.concatenate([topology.edges[:, 0], topology.edges[:, 1]])
    j = np.concatenate([topology.edges[:, 1], topology.edges[:, 0]])
    degree = np.bincount(i, minlength=len(rest)).astype(float)

    def laplacian(x):
        out = degree[:, None] * x
        np.subtract.at(out, i, x[j])
        return out

    for _ in range(iterations):
        covariance = np.zeros((len(rest), 3, 3))
        np.add.at(covariance, i, (rest[i] - rest[j])[:, :, None] * (current[i] - current[j])[:, None, :])
        u, _, vt = np.linalg.svd(covariance)
        rotation = np.matmul(vt.transpose(0, 2, 1), u.transpose(0, 2, 1))
        flip = np.linalg.det(rotation) < 0
        u[flip, :, -1] *= -1
        rotation[flip] = np.matmul(vt[flip].transpose(0, 2, 1), u[flip].transpose(0, 2, 1))
        rhs = np.zeros_like(rest)
        np.add.at(rhs, i, 0.5 * np.einsum('nij,nj->ni', rotation[i] + rotation[j], rest[i] - rest[j]))
        x = current.copy()
        r = np.where(free[:, None], rhs - laplacian(x), 0)
        d = r.copy()
        rr = np.sum(r * r, axis=0)
        for _ in range(solver_steps):
            if rr.max() < 1e-20:
                break
            ad = np.where(free[:, None], laplacian(d), 0)
            step = rr / np.maximum(np.sum(d * ad, axis=0), 1e-300)
            x += step * d
            r -= step * ad
            new_rr = np.sum(r * r, axis=0)
            d = r + (new_rr / np.maximum(rr, 1e-300)) * d
            rr = new_rr
        current = x
    mask = ((alpha > 0) | (np.linalg.norm(current - rest, axis=1) > 0)).astype(float)
    return topology.expand(vertices, rest, current, mask)
