"""Semantic SubjectGraph (`studio-subject-graph/v1`) and fail-closed validator.

Enforces P04.3 invariants:
- Immutable semantic ``part_id`` matching ``[a-z][a-z0-9_]{0,63}``
- Exact 11 relation tokens across acyclic, directed general, and symmetric classes
- Kahn topological sort acyclicity over ``{part_of, layer, support, contains}``
- Affine orthonormal 4x4 socket matrices (last row [0,0,0,1] <= 1e-6,
  ``||R^T R - I||_F <= 1e-5``, ``|det(R) - 1| <= 1e-5``)
- Reflected symmetry check for ``symmetry_pair`` edges within ``1e-3 m``
  unless exempted by ``protected_asymmetry[]``.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import re
from collections import deque
from typing import Any

from studio_core.actor_contract import validate_face_mode
from studio_core.io import SchemaError
from studio_core.sealed import optional_sha256
from studio_core.types import finite, need

SUBJECT_GRAPH_SCHEMA = "studio-subject-graph/v1"
_PART_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")

GEOMETRY_ROLES = frozenset(
    {
        "organic_skin",
        "deforming_hero",
        "rigid_prop",
        "hair",
        "garment",
        "hardware",
        "volume",
        "card",
    }
)
SYMMETRY_SIDES = frozenset({"C", "L", "R"})
ACYCLIC_RELATIONS = frozenset({"part_of", "layer", "support", "contains"})
DIRECTED_GENERAL_RELATIONS = frozenset({"attached_to", "joint"})
SYMMETRIC_RELATIONS = frozenset({"adjacent", "symmetry_pair", "clearance", "contact", "material_boundary"})
ALL_RELATIONS = ACYCLIC_RELATIONS | DIRECTED_GENERAL_RELATIONS | SYMMETRIC_RELATIONS
assert len(ALL_RELATIONS) == 11


def _det3(m: list[list[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def _validate_matrix_4x4(mat: Any, label: str) -> list[list[float]]:
    if not isinstance(mat, list) or len(mat) != 4:
        raise SchemaError(f"{label}: matrix_4x4 must be a 4x4 nested list")
    out: list[list[float]] = []
    for row in mat:
        if not isinstance(row, list) or len(row) != 4 or not all(finite(v) for v in row):
            raise SchemaError(f"{label}: matrix_4x4 rows must contain 4 finite numbers")
        out.append([float(v) for v in row])
    expected_last = (0.0, 0.0, 0.0, 1.0)
    if any(abs(out[3][j] - expected_last[j]) > 1e-6 for j in range(4)):
        raise SchemaError(f"{label}: affine last row must be [0, 0, 0, 1] within 1e-6")
    # Compute ||R^T R - I||_F
    frob_sq = 0.0
    for i in range(3):
        for j in range(3):
            dot = sum(out[k][i] * out[k][j] for k in range(3))
            diff = dot - (1.0 if i == j else 0.0)
            frob_sq += diff * diff
    frob = math.sqrt(frob_sq)
    if frob > 1e-5:
        raise SchemaError(f"{label}: rotation matrix not orthonormal (||R^T R - I||_F={frob:.3e} > 1e-5)")
    det = _det3(out)
    if abs(det - 1.0) > 1e-5:
        raise SchemaError(f"{label}: rotation matrix det(R)={det:.6f} violates |det(R)-1| <= 1e-5")
    return out


def _reflect_point(pt: tuple[float, float, float], axis: str, offset_m: float) -> tuple[float, float, float]:
    x, y, z = pt
    if axis == "X":
        return (2.0 * offset_m - x, y, z)
    if axis == "Y":
        return (x, 2.0 * offset_m - y, z)
    return (x, y, 2.0 * offset_m - z)


@dataclasses.dataclass(frozen=True)
class SubjectNode:
    part_id: str
    parent_id: str | None
    geometry_role: str
    symmetry_side: str
    protected_asymmetry: tuple[str, ...]
    sockets: dict[str, dict[str, Any]]
    retopo_anchor_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "part_id": self.part_id,
            "parent_id": self.parent_id,
            "geometry_role": self.geometry_role,
            "symmetry_side": self.symmetry_side,
            "protected_asymmetry": list(self.protected_asymmetry),
            "sockets": copy.deepcopy(self.sockets),
            "retopo_anchor_hash": self.retopo_anchor_hash,
        }


@dataclasses.dataclass(frozen=True)
class SubjectEdge:
    src: str
    dst: str
    relation: str
    params: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "relation": self.relation,
            "params": copy.deepcopy(self.params),
        }


@dataclasses.dataclass(frozen=True)
class SubjectGraph:
    schema: str
    subject_id: str
    identity_bible_sha256: str
    sym_plane: dict[str, Any]
    nodes: tuple[SubjectNode, ...]
    edges: tuple[SubjectEdge, ...]
    face_mode: str | None = None          # omitted from records that never declared it

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "subject_id": self.subject_id,
            "identity_bible_sha256": self.identity_bible_sha256,
            "sym_plane": copy.deepcopy(self.sym_plane),
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            **({} if self.face_mode is None else {"face_mode": self.face_mode}),
        }

    def sha256(self) -> str:
        from studio_core.types import token

        return token(self.to_dict())

    def get_socket(self, part_id: str, socket_name: str) -> dict[str, Any] | None:
        for node in self.nodes:
            if node.part_id == part_id:
                sock = node.sockets.get(socket_name)
                return copy.deepcopy(sock) if sock is not None else None
        return None

    def symmetric_partner(self, part_id: str) -> str | None:
        for edge in self.edges:
            if edge.relation == "symmetry_pair":
                if edge.src == part_id:
                    return edge.dst
                if edge.dst == part_id:
                    return edge.src
        return None


def validate_subject_graph(graph: SubjectGraph | dict[str, Any]) -> SubjectGraph:
    """Validate a ``studio-subject-graph/v1`` record fail-closed and return typed ``SubjectGraph``."""
    doc = graph.to_dict() if isinstance(graph, SubjectGraph) else graph
    need(isinstance(doc, dict), "SubjectGraph must be an object")
    schema = doc.get("schema", SUBJECT_GRAPH_SCHEMA)
    need(schema == SUBJECT_GRAPH_SCHEMA, f"Unsupported SubjectGraph schema: {schema!r}")
    subject_id = doc.get("subject_id")
    need(isinstance(subject_id, str) and bool(subject_id.strip()), "SubjectGraph subject_id required")
    bible_sha = doc.get("identity_bible_sha256", "")
    bible_sha = optional_sha256(bible_sha, "identity_bible_sha256")

    sym_plane = doc.get("sym_plane") or {"axis": "X", "offset_m": 0.0}
    need(isinstance(sym_plane, dict), "sym_plane must be an object")
    axis = sym_plane.get("axis")
    offset_m = sym_plane.get("offset_m", 0.0)
    need(axis in ("X", "Y", "Z"), f"Invalid sym_plane.axis: {axis!r}")
    need(finite(offset_m), "sym_plane.offset_m must be finite")
    offset_m = float(offset_m)

    raw_nodes = doc.get("nodes")
    need(isinstance(raw_nodes, list), "SubjectGraph nodes must be a list")
    nodes_by_id: dict[str, SubjectNode] = {}
    parsed_nodes: list[SubjectNode] = []

    for row in raw_nodes:
        need(isinstance(row, dict), "SubjectNode must be an object")
        pid = row.get("part_id")
        need(isinstance(pid, str) and _PART_ID_RE.fullmatch(pid) is not None, f"Invalid part_id: {pid!r}")
        need(pid not in nodes_by_id, f"Duplicate part_id: {pid!r}")
        role = row.get("geometry_role")
        need(role in GEOMETRY_ROLES, f"Invalid geometry_role for {pid}: {role!r}")
        side = row.get("symmetry_side", "C")
        need(side in SYMMETRY_SIDES, f"Invalid symmetry_side for {pid}: {side!r}")
        prot_asym = row.get("protected_asymmetry") or []
        need(isinstance(prot_asym, list) and all(isinstance(x, str) for x in prot_asym), f"Invalid protected_asymmetry for {pid}")
        sockets_raw = row.get("sockets") or {}
        need(isinstance(sockets_raw, dict), f"sockets for {pid} must be an object")
        sockets_clean: dict[str, dict[str, Any]] = {}
        for sname, sdata in sockets_raw.items():
            need(isinstance(sname, str) and bool(sname.strip()), f"Invalid socket name on {pid}")
            need(isinstance(sdata, dict), f"Socket {pid}.{sname} must be an object")
            mat = _validate_matrix_4x4(sdata.get("matrix_4x4"), f"{pid}.{sname}")
            rad = sdata.get("radius_m", 0.0)
            need(finite(rad) and float(rad) >= 0.0, f"Invalid radius_m on {pid}.{sname}")
            axis_role = sdata.get("axis_role", "")
            need(isinstance(axis_role, str), f"Invalid axis_role on {pid}.{sname}")
            sockets_clean[sname] = {"matrix_4x4": mat, "radius_m": float(rad), "axis_role": axis_role}
        anchor_hash = row.get("retopo_anchor_hash", "")
        anchor_hash = optional_sha256(anchor_hash, f"retopo_anchor_hash on {pid}")
        parent_id = row.get("parent_id")
        need(parent_id is None or isinstance(parent_id, str), f"Invalid parent_id on {pid}")
        node = SubjectNode(
            part_id=pid,
            parent_id=parent_id,
            geometry_role=role,
            symmetry_side=side,
            protected_asymmetry=tuple(prot_asym),
            sockets=sockets_clean,
            retopo_anchor_hash=anchor_hash,
        )
        nodes_by_id[pid] = node
        parsed_nodes.append(node)

    # Validate parent_id references and detect parent_id hierarchy cycles
    parent_adj: dict[str, list[str]] = {pid: [] for pid in nodes_by_id}
    parent_indeg: dict[str, int] = {pid: 0 for pid in nodes_by_id}
    for node in parsed_nodes:
        if node.parent_id is not None:
            need(node.parent_id != node.part_id, f"Self-loop parent_id on {node.part_id}")
            need(node.parent_id in nodes_by_id, f"Dangling parent_id {node.parent_id!r} on {node.part_id}")
            parent_adj[node.part_id].append(node.parent_id)
            parent_indeg[node.parent_id] += 1
    pq: deque[str] = deque(pid for pid, d in parent_indeg.items() if d == 0)
    pvisited = 0
    while pq:
        pu = pq.popleft()
        pvisited += 1
        for pv in parent_adj[pu]:
            parent_indeg[pv] -= 1
            if parent_indeg[pv] == 0:
                pq.append(pv)
    need(pvisited == len(nodes_by_id), "SubjectGraph contains a cycle across parent_id references")

    raw_edges = doc.get("edges") or []
    need(isinstance(raw_edges, list), "SubjectGraph edges must be a list")
    parsed_edges: list[SubjectEdge] = []
    adj: dict[str, list[str]] = {pid: [] for pid in nodes_by_id}
    indeg: dict[str, int] = {pid: 0 for pid in nodes_by_id}

    for erow in raw_edges:
        need(isinstance(erow, dict), "SubjectEdge must be an object")
        src = erow.get("src")
        dst = erow.get("dst")
        rel = erow.get("relation")
        need(isinstance(src, str) and src in nodes_by_id, f"Dangling edge src: {src!r}")
        need(isinstance(dst, str) and dst in nodes_by_id, f"Dangling edge dst: {dst!r}")
        need(src != dst, f"Self-loop edge rejected on {src!r}")
        need(isinstance(rel, str) and rel in ALL_RELATIONS, f"Unknown SubjectGraph relation: {rel!r}")
        params = erow.get("params") or {}
        need(isinstance(params, dict), f"Edge params must be an object for {src}->{dst}")
        edge = SubjectEdge(src=src, dst=dst, relation=rel, params=copy.deepcopy(params))
        parsed_edges.append(edge)

        if rel in ACYCLIC_RELATIONS:
            adj[src].append(dst)
            indeg[dst] += 1

    # Kahn topological sort over ACYCLIC_RELATIONS
    q: deque[str] = deque(pid for pid, d in indeg.items() if d == 0)
    visited = 0
    while q:
        u = q.popleft()
        visited += 1
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    need(
        visited == len(nodes_by_id),
        "SubjectGraph contains a cycle across acyclic relations (part_of/layer/support/contains)",
    )

    # Validate symmetry_pair edges (side, role, socket names, reflected origins, and radii)
    seen_sym_pairs: set[tuple[str, str]] = set()
    for edge in parsed_edges:
        if edge.relation != "symmetry_pair":
            continue
        pair_key = (min(edge.src, edge.dst), max(edge.src, edge.dst))
        need(pair_key not in seen_sym_pairs, f"Duplicate symmetry_pair edge for {pair_key}")
        seen_sym_pairs.add(pair_key)
        a = nodes_by_id[edge.src]
        b = nodes_by_id[edge.dst]
        need(
            {a.symmetry_side, b.symmetry_side} == {"L", "R"},
            f"symmetry_pair({a.part_id}, {b.part_id}) requires opposite L/R sides",
        )
        need(
            a.geometry_role == b.geometry_role,
            f"symmetry_pair({a.part_id}, {b.part_id}) requires matching geometry_role",
        )
        exempt = set(a.protected_asymmetry) | set(b.protected_asymmetry)
        sa = set(a.sockets)
        sb = set(b.sockets)
        missing_sockets = (sa ^ sb) - exempt
        need(
            not missing_sockets,
            f"symmetry_pair({a.part_id}, {b.part_id}) mismatched sockets: {sorted(missing_sockets)}",
        )
        for sname in sorted(sa & sb):
            if sname in exempt:
                continue
            ma = a.sockets[sname]["matrix_4x4"]
            mb = b.sockets[sname]["matrix_4x4"]
            oa = (ma[0][3], ma[1][3], ma[2][3])
            ob = (mb[0][3], mb[1][3], mb[2][3])
            reflected = _reflect_point(oa, axis, offset_m)
            err = math.dist(reflected, ob)
            need(
                err <= 1e-3,
                f"symmetry_pair({a.part_id}, {b.part_id}) socket {sname!r} asymmetry {err:.4e} m > 1e-3 m",
            )
            ra = a.sockets[sname]["radius_m"]
            rb = b.sockets[sname]["radius_m"]
            need(
                abs(ra - rb) <= 1e-3,
                f"symmetry_pair({a.part_id}, {b.part_id}) socket {sname!r} radius asymmetry {abs(ra - rb):.4e} m > 1e-3 m",
            )

    return SubjectGraph(
        schema=SUBJECT_GRAPH_SCHEMA,
        subject_id=subject_id,
        identity_bible_sha256=bible_sha,
        sym_plane={"axis": axis, "offset_m": offset_m},
        nodes=tuple(parsed_nodes),
        edges=tuple(parsed_edges),
        face_mode=None if doc.get("face_mode") is None else validate_face_mode(doc["face_mode"]),
    )
