"""Mount shared Blender shopfronts on the generated shop-window atlas."""
from dataclasses import replace

import numpy as np

from app import housewindows
from scenery import facades

PREFIX = "shopwall_"
PANES = np.asarray(facades.shop_windows()) / facades.PX
# Blender's four shopfront frames share this centred opening in metres.
FRAME_SIZE = (2.4, 1.8)


def sites(scan, pieces, root):
    """Find complete storefront panes on root's drawn walls with their stock night mask. Pure."""
    found = {}
    for owner, (index, _, _), v, triangles in pieces:
        mesh = scan["meshes"][index]
        if owner != root or not mesh["renderable"]:
            continue
        name = scan["materials"][mesh["material"]].name
        source = name.removeprefix(PREFIX)
        if not source.startswith("shp_"):
            continue
        level = source.rsplit("_", 1)[-1]
        level = int(level) if level in ("0", "1", "2") else 0
        uv = v["uv"].astype(float)
        if name.startswith(PREFIX):
            uv[:, 1] -= .5
        for face in triangles:
            xyz = v["pos"][face].astype(float)
            for matrix, pane in housewindows._openings_on_face(xyz, uv[face], PANES, FRAME_SIZE):
                key = tuple(matrix[3, :3].round(3))
                found.setdefault(key, (matrix.ravel().tolist(), facades._is_lit(level, pane)))
    return list(found.values())


def surface(scan, slot, vertices, *, original=False):
    """Keep the original plaster, moving its UVs between the painted and blank bands of the same shop atlas."""
    current = scan["materials"][slot]
    painted = not current.name.startswith(PREFIX)
    if painted == original:
        return slot, vertices
    name = current.name.removeprefix(PREFIX) if original else PREFIX + current.name
    target = next((i for i, material in enumerate(scan["materials"]) if material.name == name), None)
    if target is None:
        target = len(scan["materials"])
        scan["materials"].append(replace(current, name=name))
    moved = vertices.copy()
    # Only the middle two quarters carry shopfront paint. Half a repeat maps both to bare plaster.
    moved["uv"][:, 1] += -.5 if original else .5
    return target, moved
