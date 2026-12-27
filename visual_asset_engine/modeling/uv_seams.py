"""UV seams in the portable vertex/triangle/UV record. Pure Python.

The record holds one UV per vertex, so a vertex on a seam is duplicated once per
distinct UV, as OBJ and glTF exporters do. Original vertices keep their indices
and duplicates are appended, so an unseamed mesh yields exactly the same record
as before. `sources` names the original vertex of each appended duplicate.
"""
import math

TOLERANCE = 1e-6


def split_corners(positions, faces, corner_uvs):
    """Return (vertices, faces, uvs, sources) from per-corner UVs."""
    if len(faces) != len(corner_uvs):
        raise ValueError('Corner UVs do not cover the triangles')
    vertices = [list(p) for p in positions]
    uvs = [None] * len(vertices)
    sources = []
    variants = {}                        # original vertex -> its record indices
    out = []
    for face, corners in zip(faces, corner_uvs):
        row = []
        for vertex, uv in zip(face, corners):
            known = variants.setdefault(vertex, [])
            for index in known:
                if math.dist(uvs[index], uv) <= TOLERANCE:
                    break
            else:
                if known:
                    index = len(vertices)
                    vertices.append(list(positions[vertex]))
                    uvs.append(None)
                    sources.append(vertex)
                else:
                    index = vertex
                uvs[index] = list(uv)
                known.append(index)
            row.append(index)
        out.append(row)
    return vertices, out, uvs, sources


def expand(values, sources):
    """Extend a per-original-vertex list (mask, alpha) over the duplicates."""
    return list(values) + [values[source] for source in sources]


def seam_weld(geometry, sources):
    """Check `sources` against a record; map each vertex to its original, or None."""
    if sources is None:
        return None
    vertices = geometry['vertices']
    if geometry['uvs'] is None or not isinstance(sources, list) or not 1 <= len(sources) < len(vertices):
        raise ValueError('Invalid UV seam table')
    first = len(vertices) - len(sources)
    for offset, source in enumerate(sources):
        if type(source) is not int or not 0 <= source < first or vertices[source] != vertices[first + offset]:
            raise ValueError('UV seam duplicate does not coincide with its source vertex')
    return list(range(first)) + sources
