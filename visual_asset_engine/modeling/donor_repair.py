"""Geometry core for local donor-mesh repair (P05.4). Pure NumPy, no Blender.

Covers the welded topology map, geodesic edit zones and seam-locked Taubin smoothing.
Custom-normal rotation, ARAP/cage fitting and donor intake are not implemented here.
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
