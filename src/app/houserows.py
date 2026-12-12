"""Reflow residential window rows using the same atlas placements for paint and Blender models."""
import math

import numpy as np

from app import housefacades, housewindows
from scenery import facades
from track import kn5


def layouts(scan, pieces, root, entrances, floor):
    """Extract (matrix, night flag, source material slot, pane index) once per retained opening. Pure."""
    names = {material.name: i for i, material in enumerate(scan["materials"])}
    found = {}
    for owner, (i, _, _), verts, faces in pieces:
        mesh = scan["meshes"][i]
        if owner != root or not mesh["renderable"]:
            continue
        slot = mesh["material"]
        name = scan["materials"][slot].name.removeprefix("openingpanel_")
        if name.split("_")[0] not in ("fac", "windowwall") or housefacades.is_relocated(scan["materials"][slot]):
            continue
        slot = names.get(name, slot)
        if housefacades.is_openings(scan["materials"][slot]):
            slot = housefacades._source(slot, scan)
        level = name.rsplit("_", 1)[-1]
        level = int(level) if level in ("0", "1", "2") else 0
        kept = faces if floor is None else faces[verts["pos"][faces, 1].min(1) < floor]
        for face in kept:
            for matrix, pane in housewindows._openings_on_face(verts["pos"][face].astype(float),
                                                               verts["uv"][face].astype(float)):
                # Both windings and both halves can report the same centre. KN5 input rounds to millimetres.
                key = tuple(np.round(matrix[3, :3], 3))
                found.setdefault(key, (matrix.ravel().tolist(), facades._is_lit(level, pane), slot, pane))
    return list(found.values())


def _unit(vector):
    return vector / np.linalg.norm(vector)


def _walls(layout):
    """Separate rows by elevation, facing direction and wall plane. Pure."""
    walls = []
    for site in layout:
        matrix = np.asarray(site[0]).reshape(4, 4)
        centre = matrix[3, :3]
        normal = _unit(matrix[2, :3])
        for origin, face_normal, axis, row in walls:
            # One centimetre covers exporter rounding; it still separates offset window planes and ledges.
            if (abs(centre[1] - origin[1]) < .01 and normal @ face_normal > .99999 and
                    abs((centre - origin) @ face_normal) < .01):
                break
        else:
            origin, face_normal, axis, row = centre, normal, _unit(matrix[0, :3]), []
            walls.append((origin, face_normal, axis, row))
        row.append((float((centre - origin) @ axis), site))
    return walls


def _door_intervals(origin, normal, axis, row, entrances):
    """Projected entrance intervals on the current wall that overlap this storey's glass. Pure."""
    intervals = []
    half_height = max(np.linalg.norm(site[0][4:7]) for _, site in row) / 2
    for doors in entrances.values():
        for door in doors:
            matrix = np.asarray(door).reshape(4, 4)
            threshold = matrix[3, :3]
            door_width = np.linalg.norm(matrix[0, :3])
            # Both entrances and windows are mounted proud of the facade. The tolerance includes the panel offsets.
            if (abs(normal @ _unit(matrix[2, :3])) < .995 or abs((threshold - origin) @ normal) > .10 or
                    threshold[1] >= origin[1] + half_height or threshold[1] + 2 * matrix[1, 1] <= origin[1] - half_height):
                continue
            at = (threshold - origin) @ axis
            intervals.append((at - door_width / 2, at + door_width / 2))
    return intervals


def _bay(site):
    """Source atlas bay width on the wall for a row that has no other spacing sample. Pure."""
    matrix, _, _, pane = site
    x, y, right, _, _ = facades.sheet_windows()[pane]
    columns = 3 if y < 256 else 4 if y < 512 else 5
    return np.linalg.norm(matrix[:3]) * facades.PX / (columns * (right - x))


def _runs(layout, entrances):
    """Split coplanar window rows at blocked entrances and gaps wider than a bay. Pure."""
    runs = []
    for origin, normal, axis, row in _walls(layout):
        row.sort(key=lambda pair: pair[0])
        doors = _door_intervals(origin, normal, axis, row, entrances)
        pitch = np.median([_bay(site) for _, site in row])
        if len(row) > 2:
            # The smaller observed gaps describe adjacent bays even if a contiguous part of this facade is blank.
            pitch = max(pitch, float(np.percentile(np.diff([at for at, _ in row]), 25)))
        last = None
        for at, site in row:
            half_width = np.linalg.norm(site[0][:3]) / 2
            if any(lo - half_width < at < hi + half_width for lo, hi in doors):
                continue
            # 1.5 pitches separates one normal bay from a missing bay (two pitches).
            if last is None or at - last > pitch * 1.5 or any(last <= hi and at >= lo for lo, hi in doors):
                run = []
                runs.append((axis, run))
            run.append((at, site))
            last = at
    return runs


def placements(layout, percent, entrances):
    """Pair each retained source opening with its evenly spaced position in the requested row density. Pure."""
    if percent >= 100:
        return [(site, site) for site in layout]
    if percent <= 0 or not layout:
        return []
    runs = _runs(layout, entrances)
    counts, remainders = [], []
    for _, run in runs:
        n, frac = divmod(len(run) * percent, 100)
        counts.append(int(n))
        remainders.append(frac)
    target = math.floor(sum(len(run) for _, run in runs) * percent / 100 + .5)
    for i in sorted(range(len(runs)), key=remainders.__getitem__, reverse=True)[:target - sum(counts)]:
        counts[i] += 1
    keep = []
    for (axis, run), count in zip(runs, counts):
        # Even positions in the occupied span give equal side margins; no opening moves past its original end bays.
        positions = [pos for pos, _ in run]
        for j in range(count):
            fractional = (j + .5) * len(run) / count - .5
            index = min(int(fractional + .5), len(run) - 1)
            position, source = run[index]
            raw, lit, slot, pane = source
            dest = np.interp(fractional, np.arange(len(run)), positions)
            matrix = np.array(raw, dtype=float).reshape(4, 4)
            matrix[3, :3] += axis * (dest - position)
            keep.append((source, (matrix.ravel().tolist(), lit, slot, pane)))
    return keep


def density(layout, percent, entrances):
    """Return the displayed openings after spacing each row. Pure."""
    return [site for _, site in placements(layout, percent, entrances)]


def selection(pairs, at, hidden):
    """Match removals to source points on the facade, before reflow or mounting offsets. Pure."""
    if not pairs:
        return [], []
    sources = np.array([source[0] for source, _ in pairs])
    normals = sources[:, 8:11]
    points = sources[:, 12:15] - at - housewindows.MOUNT_OFFSET * normals / np.linalg.norm(normals, axis=1)[:, None]
    keep = np.ones(len(points), bool)
    for point in hidden:
        # Copied KN5 vertices are rounded to millimetres. A centimetre still separates adjacent openings.
        keep &= np.max(np.abs(points - point), axis=1) >= .01
    return points.round(4).tolist(), np.flatnonzero(keep).tolist()


def painted(layout):
    """Yield material slot, KN5 vertices and outward faces for each relocated alpha-atlas window. Pure."""
    panes = facades.sheet_windows()
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype="<u2")
    for raw, _, slot, pane in layout:
        x, y, right, bottom, shuttered = panes[pane]
        # Include the 24-pixel shutters and their reveals, the sill and the brick band's stone lintel.
        pad = 30 if shuttered else 9
        left, top, end, foot = x - pad, y - 15, right + pad + 1, bottom + 14
        pixels = np.array([(left, foot), (end, foot), (end, top), (left, top)])
        local = (pixels - [(x + right)/2, (y + bottom)/2]) / [right - x, y - bottom]
        matrix = np.asarray(raw).reshape(4, 4)
        verts = np.zeros(4, dtype=kn5.VERTEX)
        verts["pos"] = matrix[3, :3] + local @ matrix[:2, :3]
        verts["normal"] = _unit(matrix[2, :3])
        verts["tangent"] = _unit(matrix[0, :3])
        verts["uv"] = pixels / facades.PX - [0, 1]
        yield slot, verts, faces
