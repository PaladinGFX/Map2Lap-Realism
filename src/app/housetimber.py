"""Build surface joinery between real facade openings and structural storey boundaries."""
import math

import numpy as np

from app import housewindows, modelmesh
from track import kn5

# A visible 15 cm post with slimmer rails and braces suits both farmhouses and town houses.
POST, RAIL, BRACE = .15, .12, .105
# KN5 positions are rounded to millimetres. Merge coincident edges, including newly split storeys.
WELD = .006
# The beam face sits 7 mm proud of its infill, behind the model-window mount at 1 cm.
RELIEF = .007
# The generator stamps separate windows 3 cm proud of the wall and writes large coordinates as floats.
MOUNT = .09


def _union(intervals):
    """Union of overlapping or welded intervals. Pure."""
    result = []
    for lo, hi in sorted(intervals):
        if result and lo <= result[-1][1] + WELD:
            result[-1] = (result[-1][0], max(result[-1][1], hi))
        elif hi > lo:
            result.append((lo, hi))
    return result


def _free(lo, hi, blocked):
    """Complement of occupied spans within a post or rail. Pure."""
    start = lo
    for a, b in _union(blocked):
        if a >= hi:
            break
        if b <= start:
            continue
        if a > start:
            yield start, a
        start = max(start, b)
    if start < hi:
        yield start, hi


def _planes(walls):
    """Collect actual upright wall triangles by plane, independent of atlas UVs and reverse faces. Pure."""
    planes = []
    for vertices, faces in walls:
        for tri in vertices["pos"][faces].astype(float):
            n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            length = np.linalg.norm(n)
            if length < 1e-8 or abs(n[1]) > length * .01 or np.ptp(tri[:, 1]) <= WELD:
                continue
            n[1] = 0.
            n /= np.linalg.norm(n)
            for origin, normal, axis, panel in planes:
                # The first winding is the generator's exterior. Reverse windings project into the same panel.
                if abs(normal @ n) > .9999 and np.abs((tri - origin) @ normal).max() < WELD:
                    break
            else:
                origin, normal, axis, panel = tri[0], n, np.array([n[2], 0., -n[0]]), []
                planes.append((origin, normal, axis, panel))
            panel.append(np.column_stack(((tri - origin) @ axis, tri[:, 1])))
    return planes


def _weld_heights(triangles):
    """Align the heights of the same storey edge after KN5 clipping and float32 conversion. Pure."""
    levels, inverse = np.unique(triangles[:, :, 1], return_inverse=True)
    welded = levels.copy()
    start = 0
    for i, level in enumerate(levels):
        if level - levels[start] > WELD:
            start = i
        welded[i] = levels[start]
    result = triangles.copy()
    result[:, :, 1] = welded[inverse].reshape(triangles[:, :, 1].shape)
    return result


def _cross_section(tris, y):
    """Covered horizontal intervals just inside a slab of triangular wall faces. Pure."""
    v = tris[:, :, 1]
    sel = (v.min(1) < y) & (v.max(1) > y)
    if not sel.any():
        return []
    p = tris[sel]
    q = np.roll(p, 1, axis=1)
    crosses = (p[:, :, 1] > y) != (q[:, :, 1] > y)
    a, b = p[crosses], q[crosses]
    x = a[:, 0] + (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1])
    x = x.reshape(-1, 2)
    return _union(zip(x.min(1), x.max(1)))


def _finish_edges(tris, lower, upper):
    """Horizontal edges where the actual extent of the timber finish changes across a storey. Pure."""
    for y in np.unique(tris[:, :, 1]):
        if not lower + WELD < y < upper - WELD:
            continue
        before = _cross_section(tris, y - .00001)
        after = _cross_section(tris, y + .00001)
        if len(before) != len(after) or not np.allclose(before, after, rtol=0., atol=WELD):
            yield y


def _supported(tris, bottom, top):
    """Full-height bays supported on every triangle slab, including concave wall cut-outs. Pure."""
    levels = sorted({bottom, top, *tris[:, :, 1][(tris[:, :, 1] > bottom) & (tris[:, :, 1] < top)]})
    common = None
    for a, b in zip(levels, levels[1:]):
        if b - a < 1e-8:
            continue
        inset = min((b - a) * .1, .00001)
        for y in (a + inset, b - inset):
            spans = _cross_section(tris, y)
            common = spans if common is None else _union(
                (max(lo, x), min(hi, end)) for lo, hi in common for x, end in spans if max(lo, x) < min(hi, end))
            if not common:
                return []
    return common or []


def _openings(origin, normal, axis, layout, entrances, style):
    """Project window and door silhouettes onto this wall and leave a slim plaster reveal. Pure."""
    holes = []
    openings = []
    for raw, _, _, pane in layout:
        lo, hi = housewindows.bounds(style, pane)
        openings.append((raw, (lo[0], hi[0], lo[1], hi[1])))
    openings.extend((raw, (-.5, .5, 0., 2.)) for group in entrances.values() for raw in group)
    for raw, (left, right, base, head) in openings:
        m = np.asarray(raw).reshape(4, 4)
        delta = m[3, :3] - origin
        z = m[2, :3]
        if abs(delta @ normal) > MOUNT or abs(z @ normal) < .99 * np.linalg.norm(z):
            continue
        along = delta @ axis
        dx = m[0, :3] @ axis
        x0, x1 = sorted((along + left * dx, along + right * dx))
        y0, y1 = sorted((m[3, 1] + base * m[1, 1], m[3, 1] + head * m[1, 1]))
        reveal = .045
        holes.append((x0 - reveal, x1 + reveal, y0 - reveal, y1 + reveal))
    return holes


def _rect(left, right, bottom, top, axis):
    return [(left, bottom), (right, bottom), (right, top), (left, top)], axis


def _posts(left, right, holes):
    """Place jambs outside the openings, corner posts, and evenly spaced posts in blank wall beds. Pure."""
    posts = [(left, left + POST), (right - POST, right)]
    apertures = _union((max(x0, left), min(x1, right)) for x0, x1, _, _ in holes if x1 > left and x0 < right)
    for x0, x1 in apertures:
        posts.extend(((max(left, x0 - POST), x0), (x1, min(right, x1 + POST))))
    free = _free(left, right, [(lo - POST, hi + POST) for lo, hi in apertures])
    for lo, hi in free:
        # Keep a free brace bay roughly the width of a room's wall panel. A remainder is shared evenly.
        bays = max(1, math.ceil((hi - lo) / 2.7))
        for index in range(1, bays):
            x = lo + index * (hi - lo) / bays
            posts.append((x - POST / 2, x + POST / 2))
    return _union(posts)


def _braced(left, right, bottom, top, reverse):
    """One brace from the sill into the adjacent upright, with its grain running down the member. Pure."""
    width, height = right - left, top - bottom
    # Exceptionally narrow or squat spandrels are simple plaster infill; a diagonal would clutter the opening.
    if min(width, height) < .36 or not .30 <= width / height <= 3.1:
        return
    # Major braces bear on the sill and are tenoned into the adjacent upright. Their upper joint sits
    # below a head plate even when a deep projecting roof fascia masks the top few decimetres of the wall.
    rise = height * .78 if height > 1.8 else height * .86
    span = math.hypot(width, rise)
    foot = BRACE * span / rise
    shoulder = BRACE * span / width
    end = bottom + rise
    points = [(left, bottom), (left + foot, bottom), (right, end - shoulder), (right, end)]
    if reverse:
        points = [(left + right - x, y) for x, y in reversed(points)]
    yield points, np.array([-width if reverse else width, rise]) / span


def _members(left, right, bottom, top, holes):
    """Lay out contiguous timbers in a supported rectangular wall panel. Pure."""
    if right - left <= POST * 3 or top - bottom < RAIL * 3:
        return
    holes = [hole for hole in holes if hole[3] > bottom and hole[2] < top and hole[1] > left and hole[0] < right]
    # Narrow cornices and plinths can carry an edge board but have no room for a framed bay.
    if top - bottom < .75:
        for a, b in _free(left, right, [(x0, x1) for x0, x1, y0, y1 in holes if y0 < top and top - RAIL < y1]):
            yield _rect(a, b, top - RAIL, top, (1, 0))
        return
    for lo, hi in ((bottom, bottom + RAIL), (top - RAIL, top)):
        for a, b in _free(left, right, [(x0, x1) for x0, x1, y0, y1 in holes if y0 < hi and lo < y1]):
            yield _rect(a, b, lo, hi, (1, 0))
    foot, head = bottom + RAIL, top - RAIL
    posts = _posts(left, right, holes)
    for lo, hi in posts:
        for a, b in _free(foot, head, [(y0, y1) for x0, x1, y0, y1 in holes if x0 < hi - WELD and lo + WELD < x1]):
            yield _rect(lo, hi, a, b, (0, 1))
    for j, ((_, lo), (hi, _)) in enumerate(zip(posts, posts[1:])):
        blocked = [(y0, y1) for x0, x1, y0, y1 in holes if x0 < hi - WELD and x1 > lo + WELD]
        for a, b in _free(foot, head, blocked):
            # Window bays get actual head and sill rails, each notched between the two adjacent jambs.
            y0, y1 = a, b
            if a > foot + WELD:
                y0 = min(b, a + RAIL)
                yield _rect(lo, hi, a, y0, (1, 0))
            if b < head - WELD and b > y0:
                y1 = max(y0, b - RAIL)
                yield _rect(lo, hi, y1, b, (1, 0))
            if y1 > y0:
                reverse = (lo + hi) > left + right if holes else bool(j % 2)
                yield from _braced(lo, hi, y0, y1, reverse)


def _vertices(origin, normal, axis, members):
    """Batch joinery as single-sided surface strips with grain parallel to each beam. Pure."""
    quads, uv = [], []
    for points, grain in members:
        p = np.array(points)
        quads.append(p)
        along = np.asarray(grain)
        cross = np.array([along[1], -along[0]])
        # One texture repeat along 2 m of heartwood, sampled across a single 15 cm billet.
        uv.append(np.column_stack((p @ cross / POST, p @ along / 2.)))
    coord = np.vstack(quads)
    v = np.zeros(len(coord), kn5.VERTEX)
    v["pos"] = origin + coord[:, :1] * axis + normal * RELIEF
    v["pos"][:, 1] = coord[:, 1]
    v["uv"] = np.vstack(uv)
    v["normal"] = normal
    v["tangent"] = axis
    tri = (np.arange(len(quads), dtype=int)[:, None, None] * 4 + [[0, 1, 2], [0, 2, 3]]).reshape(-1, 3)
    return v, tri


def from_faces(walls, levels, layout, entrances, style=None):
    """Emit KN5 beam batches on the supplied timber-infill wall triangles within their actual storeys. Pure."""
    batches = []
    for origin, normal, axis, panel in _planes(walls):
        triangles = _weld_heights(np.array(panel))
        y = triangles[:, :, 1]
        lower, upper = y.min(), y.max()
        if levels:
            # Generated wall skirts can reach tens of metres into the terrain. Frame the recorded storeys
            # (including a selected cellar), and the visible plinth above their lowest floor.
            lower = max(lower, min(levels))
            if upper <= lower:
                continue
        cuts = sorted({lower, upper, *_finish_edges(triangles, lower, upper),
                       *(h for h in levels if lower + WELD < h < upper - WELD)})
        holes = _openings(origin, normal, axis, layout, entrances, style)
        members = []
        for a, b in zip(cuts, cuts[1:]):
            # Without recorded levels, divide tall walls into bays roughly one ordinary storey high.
            slices = max(1, round((b - a) / 3)) if not levels or b - a > 6 else 1
            ys = np.linspace(a, b, slices + 1)
            for bottom, top in zip(ys, ys[1:]):
                for left, right in _supported(triangles, bottom, top):
                    members.extend(_members(left, right, bottom, top, holes))
        if members:
            batches.append(_vertices(origin, normal, axis, members))
    if batches:
        # All sides and storeys share the same material and a draw until the KN5 vertex limit.
        offsets = np.cumsum([0, *(len(v) for v, _ in batches[:-1])])
        vertices = np.concatenate([v for v, _ in batches])
        faces = np.vstack([tri + n for (_, tri), n in zip(batches, offsets)])
        yield from modelmesh.pieces(vertices, faces)
