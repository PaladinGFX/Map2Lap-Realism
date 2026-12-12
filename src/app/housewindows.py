"""Fit the shared Blender windows and doors to openings on retained house faces."""
import functools
from pathlib import Path

import numpy as np

import buildings
from app import modeldata, modelimport, modelmesh
from scenery import catalogue, facades, houseshopassets

ASSETS = Path(__file__).resolve().parents[2] / "assets"
STYLES = catalogue.WINDOWS
DOORS = catalogue.DOORS
COLOURS = {"white": "#edeae2", "cream": "#e6d6ad", "pine": "#b3804f", "walnut": "#644534",
           "forest": "#39604c", "blue": "#4b6782", "red": "#8f433c", "charcoal": "#43484a"}
# Frame paint ID -> the companion shutter paint on alpine windows.
SHUTTER_PAINTS = {"white": ("Sage", "#7a8976"), "cream": ("Slate blue", "#677a83"),
                  "pine": ("Fir green", "#46594b"), "walnut": ("Olive", "#62684f"),
                  "forest": ("Light sage", "#88937e"), "blue": ("Deep slate", "#485861"),
                  "red": ("Oxblood", "#634440"), "charcoal": ("Weathered grey", "#78796d")}
SHUTTER_COLOURS = {key: value for key, (_, value) in SHUTTER_PAINTS.items()}
TRIMMED_DOORS = {"alpine_plank", "cottage_door", "glazed_entry", "double_entry", "arched_entry"}
DOOR_TRIM_COLOURS = {"white": "#d3cdc1", "cream": "#c5b48d", "pine": "#87623f", "walnut": "#50392d",
                     "forest": "#2d493c", "blue": "#394e61", "red": "#713931", "charcoal": "#34393a"}
SHUTTERS = ("alpine", "alpine_half", "alpine_closed")
# The OBJ exporter rounds UVs to four decimals. Keep complete panes whose boundary rounded inward.
UV_EPS = .0001
MOUNT_OFFSET = .01
PANES = np.array([box[:4] for box in facades.sheet_windows()]) / facades.PX


@functools.lru_cache(maxsize=len(STYLES) * (1 + len(COLOURS)))
def glb(style, colour):
    """Read the selected model, applying the selected paints to its frame, shutters or door trim."""
    if colour and colour not in COLOURS:
        raise ValueError("Unknown frame colour")
    if style in houseshopassets.SHOPFRONTS:
        path = houseshopassets.path(style)
    elif style in catalogue.OPENINGS or style in SHUTTERS:
        folder = "house-doors" if style in DOORS else "house-windows"
        path = ASSETS / folder / (style + ".glb")
    else:
        raise ValueError("Unknown door, window or shopfront")
    raw = path.read_bytes()
    if not colour:
        return raw
    document, _ = modeldata._chunks(raw)
    paints = {"frame": COLOURS[colour]}
    if style in SHUTTERS:
        paints["shutter"] = SHUTTER_COLOURS[colour]
    if style in TRIMMED_DOORS:
        paints["trim"] = DOOR_TRIM_COLOURS[colour]
    for material in document["materials"]:
        if paint := paints.get(material["name"]):
            rgb = np.array(list(bytes.fromhex(paint[1:]))) / 255
            material["pbrMetallicRoughness"]["baseColorFactor"] = [*modelimport._to_linear(rgb).tolist(), 1.]
    return modelimport._with_document(raw, document)


@functools.lru_cache(maxsize=len(DOORS))
def glazed(style):
    """Whether the selected Blender door has a separate pane material."""
    doc, _ = modeldata._chunks(glb(style, ""))
    return any(m["name"] == "glass" for m in doc["materials"])


@functools.lru_cache(maxsize=128)
def bounds(style, pane):
    """Local bounds of the Blender window or its painted atlas artwork. Pure."""
    if style in STYLES or style in SHUTTERS:
        return modeldata.load(glb(style, "")).bounds
    x, y, r, b, shutters = facades.sheet_windows()[pane]
    # The atlas includes a sill, two optional shutters, and a lintel above brick-band windows.
    extra = (28 if shutters else 8) / (r - x)
    return [[-.5 - extra, -.5 - 12 / (b - y), 0.],
            [.5 + extra, .5 + (14 / (b - y) if y >= 768 else 0.), 0.]]


def _openings_on_face(xyz, uv, panes=PANES, frame_size=(1., 1.)):
    """Map complete atlas panes on a wall triangle's bay to AC window transforms. Pure."""
    delta = uv[1:] - uv[0]
    if abs(np.linalg.det(delta)) < 1e-10:
        return
    right, down = np.linalg.solve(delta, xyz[1:] - xyz[0])
    if down[1] >= 0 or abs(right[1]) > UV_EPS * np.linalg.norm(right):
        return
    normal = np.cross(right, -down)
    length = np.linalg.norm(normal)
    if not length or abs(normal[1]) > UV_EPS * length:
        return
    normal /= length
    low, high = uv.min(0) - UV_EPS, uv.max(0) + UV_EPS
    # KN5 stores negative V, with the top of the atlas at -1; older meshes may use positive UVs.
    v_origin = np.floor(uv[:, 1].mean())
    for repeat in range(int(np.floor(low[0])), int(np.floor(high[0])) + 1):
        boxes = panes + [repeat, v_origin, repeat, v_origin]
        for pane in np.flatnonzero(((boxes[:, :2] >= low) & (boxes[:, 2:] <= high)).all(axis=1)):
            x, y, r, b = boxes[pane]
            centre_uv = np.array([(x + r) / 2, (y + b) / 2]) - uv[0]
            bary = np.linalg.solve(delta.T, centre_uv)
            if np.min(bary) < -UV_EPS or bary.sum() > 1 + UV_EPS:
                continue
            width, height = right * ((r - x) / frame_size[0]), -down * ((b - y) / frame_size[1])
            centre = xyz[0] + centre_uv @ np.array([right, down])
            # A centimetre clears the painted wall even on a track with kilometre-scale coordinates.
            matrix = np.eye(4)
            matrix[:3, :3] = [width, height, normal * min(np.linalg.norm(width), np.linalg.norm(height))]
            matrix[3, :3] = centre + normal * MOUNT_OFFSET
            yield matrix, int(pane)


def sites(vertices, faces, level):
    """Column-major placements and original night-mask flags of the visible panes in a KN5 span. Pure."""
    found = {}
    for uv, xyz in zip(vertices["uv"][faces].astype(float), vertices["pos"][faces].astype(float)):
        for matrix, pane in _openings_on_face(xyz, uv):
            # Two triangle halves or a double-sided export can describe the same pane. XYZ is exported in mm.
            found[tuple(np.round(matrix[3, :3], 3))] = (matrix.ravel().tolist(), facades._is_lit(level, pane))
    return list(found.values())


def door_sites(vertices, faces):
    """Threshold-centred poses from upright access-panel triangles, with their original front winding. Pure."""
    found = {}
    for tri in vertices["pos"][faces].astype(float):
        height = np.ptp(tri[:, 1])
        normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        length = np.linalg.norm(normal)
        if not height or not length or abs(normal[1]) > UV_EPS * length:
            continue
        normal /= length
        pair = tri[tri[:, 1] == tri[:, 1].min()]
        if len(pair) != 2:
            pair = tri[tri[:, 1] == tri[:, 1].max()]
        if len(pair) != 2:
            continue
        width = np.linalg.norm(pair[1] - pair[0])
        centre = pair.mean(0)
        centre[1] = tri[:, 1].min()
        matrix = np.eye(4)
        # Door models are one metre wide and two metres high, with the origin on their threshold.
        matrix[:3, :3] = [np.cross([0, 1, 0], normal) * width, [0, height / 2, 0],
                          normal * min(width, height / 2)]
        matrix[3, :3] = centre + normal * MOUNT_OFFSET
        # The generator emits the front first; the reverse side of the door uses mirrored UVs.
        found.setdefault(tuple(centre), matrix.ravel().tolist())
    return list(found.values())


def _shutter(seed, index):
    """Choose an alpine shutter pose from the house seed and opening index. Pure."""
    chance = buildings._hash01(seed, "shutters", index)
    if chance < .70:
        return "alpine"
    if chance < .90:
        return "alpine_half"
    return "alpine_closed"


def binding(style, colour, seed, sites):
    """Assign the selected style, repeatable shutters and the source glass's night state. Pure."""
    variants = [_shutter(seed, k) for k in range(len(sites))] if style == "alpine" else [style] * len(sites)
    return {"model": style, "colour": colour, "matrices": [matrix for matrix, _ in sites],
            "variants": variants, "lit": [lit and variant != "alpine_closed"
                                         for (_, lit), variant in zip(sites, variants)]}


@functools.lru_cache(maxsize=32)
def preview_parts(style, colour):
    """Local geometry and Blender materials for the house dialog's shared window mesh."""
    model = modeldata.load(glb(style, colour))
    parts = []
    for part in modelmesh.geometry(model, {"metres_per_unit": 1., "anchor": [0., 0., 0.]}):
        v = part["vertices"]
        parts.append((v["pos"], v["uv"], part["faces"], model.materials[part["material"]], v["normal"]))
    return parts
