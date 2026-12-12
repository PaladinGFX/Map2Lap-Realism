"""Mount upper facade finishes on the first storey plane of a retained KN5 house."""
import math

import numpy as np

from app import modelmesh


def upper_start(parameters, eave):
    """First upper storey in AC Y from the wall-top eave and generator's floors. Pure."""
    floors, height = parameters.get("floors"), parameters.get("floor_h")
    if eave is None or not isinstance(floors, int) or floors < 2 or not height or height <= 0:
        return None
    # The generator anchors floors at the eave. The skirt below street level can be many metres tall on a slope.
    level = float(eave) - (floors - 1) * height
    return level if math.isfinite(level) else None


def _intersection(vertices, a, b, level):
    """Interpolate a KN5 vertex on crossing edge a,b at the storey plane. Pure."""
    start, end = vertices[a], vertices[b]
    h0, h1 = float(start["pos"][1]), float(end["pos"][1])
    weight = (level - h0) / (h1 - h0)
    result = start.copy()
    for name in vertices.dtype.names:
        result[name] = (1 - weight) * start[name].astype(float) + weight * end[name].astype(float)
    result["pos"][1] = level
    for name in ("normal", "tangent"):
        length = np.linalg.norm(result[name])
        if length:
            result[name] /= length
    return result


def split(vertices, triangles, level):
    """Lower and upper (upper, vertices, triangles) batches split at AC Y level, with matching UV seams. Pure."""
    if not len(triangles):
        return []
    level = float(np.float32(level))
    heights = vertices["pos"][:, 1]
    y = heights[triangles]
    below, above = y.min(axis=1) < level, y.max(axis=1) > level
    # A horizontal face precisely on the plane belongs to the upper storey only.
    faces = [triangles[below & ~above].tolist(), triangles[~below].tolist()]
    cuts, intersections = [], {}
    for face in triangles[below & above]:
        polygons = [[], []]
        for i, index in enumerate(face):
            next_index = face[(i + 1) % 3]
            y0, y1 = heights[index], heights[next_index]
            if y0 <= level:
                polygons[0].append(index)
            if y0 >= level:
                polygons[1].append(index)
            if y0 < level < y1 or y1 < level < y0:
                edge = tuple(sorted((index, next_index)))
                if edge not in intersections:
                    intersections[edge] = len(vertices) + len(cuts)
                    cuts.append(_intersection(vertices, *edge, level))
                for polygon in polygons:
                    polygon.append(intersections[edge])
        for batch, polygon in zip(faces, polygons):
            batch.extend((polygon[0], a, b) for a, b in zip(polygon[1:], polygon[2:]))
    if cuts:
        vertices = np.concatenate((vertices, np.asarray(cuts, dtype=vertices.dtype)))
    return [(upper, v, tri) for upper, indices in zip((False, True), faces) if indices
            for v, tri in modelmesh.pieces(vertices, np.asarray(indices, dtype=np.intp))]


def _half(vertices, faces, level, upper):
    for above, v, tri in split(vertices, faces, level):
        if above == upper:
            yield v, tri


def shifted(vertices, height):
    """Raise a copy of the vertices by a vertical offset in metres. Pure."""
    result = vertices.copy()
    result["pos"][:, 1] += height
    return result


def wall_extension(vertices, faces, *, ground, eave, height, extra, basement):
    """Retain the shell and repeat one source storey per added level, including its original window UVs. Pure."""
    if basement:
        # A slope can expose a skirt below the cellar. Keep that deeper foundation and replace only the cellar band.
        yield from _half(vertices, faces, ground - height, False)
        yield from _half(vertices, faces, ground, True)
    elif len(faces):
        yield vertices, faces
    walls = faces[np.ptp(vertices["pos"][faces, 1], axis=1) > 0]
    bands = []
    if basement:
        bands.append((ground, [-height]))
    if extra:
        bands.append((eave - height, [height * n for n in range(1, extra + 1)]))
    for base, offsets in bands:
        for v, t in _half(vertices, walls, base, True):
            for panel, tri in _half(v, t, base + height, False):
                for offset in offsets:
                    yield shifted(panel, offset), tri


def finishes(v, tri, cuts, finish):
    """Partition triangles at ordered facade boundaries and assign each interval its finish. Pure."""
    batches = [(v, tri)]
    for level, lower in cuts:
        above = []
        for verts, faces in batches:
            for upper, part, indices in split(verts, faces, level):
                if upper:
                    above.append((part, indices))
                else:
                    yield lower, part, indices
        batches = above
    for verts, faces in batches:
        yield finish, verts, faces
