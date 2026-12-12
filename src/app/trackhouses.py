"""Per-house finishes on retained building meshes. The dialog, track preview and Save use the same geometry."""
from dataclasses import replace
import functools
import hashlib
import io
import json

import numpy as np
from PIL import Image, ImageDraw

import buildings
from app import houseboards, housechimneys, housefacades, houseroofs, houserows, houseshopfronts, housestoreys, housewindowbank, housewindows, modelmesh
from scenery import building_surfaces, facades, houseshopassets, propsmesh
from track import kn5, obj_to_kn5
from track.textures import dds_mipmaps

ROOF_TINTS = buildings.looks.ROOF_TINTS
ROOF_COLOURS = {name: ROOF_TINTS[material][i] for name, material, i in (
    ("terracotta", buildings.ROOF_SLATE, 4), ("red_brown", buildings.ROOF_SLATE, 5),
    ("orange", buildings.ROOF_SLATE, 6), ("slate_blue", buildings.ROOF_SLATE, 2),
    ("grey", buildings.ROOF_SLATE, 3), ("anthracite", buildings.ROOF_SLATE, 8),
    ("brown", buildings.ROOF_SLATE, 9), ("green", buildings.ROOF_METAL, 2),
    ("silver", buildings.ROOF_METAL, 0), ("cream", buildings.ROOF_FLAT, 2))}
FACADE_COLOURS = {name.removeprefix("bne_bld_fac_"): buildings.LOOKS[name][1]
                  for name in (*buildings.looks.FACADE_TINTS, *buildings.looks.PAINT_TINTS)}
FACADE_KINDS = {"plaster": "stu", "brick": "brw", "stone": "stw", "siding": "sid", "metal": "mtw",
                **buildings.FACADE_SURFACES}

OPTIONS = {
    "chimney": {**housechimneys.STYLES, "none": "No chimney"},
    "roof": {"flat": "Flat", "gabled": "Gabled", "hipped": "Hipped", "half_hipped": "Half-hipped",
             "skillion": "Single pitch", "pyramidal": "Pyramidal", "gambrel": "Gambrel", "mansard": "Mansard",
             "saltbox": "Saltbox", "round": "Round", "sawtooth": "Sawtooth", "dome": "Dome",
             "onion": "Onion", "spherical": "Spherical"},
    "roofMaterial": houseroofs.STYLES,
    "roofColour": {k: k.replace("_", " ").capitalize() for k in ROOF_COLOURS},
    "facadeColour": {k: k.capitalize() for k in FACADE_COLOURS},
    "windows": {"cross": "Cross-frame", "glazed": "Glazed", "barred": "Barred", **housewindows.STYLES},
    "windowColour": {k: k.capitalize() for k in housewindows.COLOURS},
    "facade": {"plaster": "Plaster", "brick": "Brick", "stone": "Stone", "siding": "Timber siding",
               "metal": "Corrugated metal", "cement_block": "Concrete block", "clay": "Clay brick", "plastic": "Vinyl siding", "timber_framing": "Timber framing", **housefacades.STYLES},
    "door": {"wood": "Panelled wood", "single": "Glazed single", "double": "Glazed double", **housewindows.DOORS},
    "doorColour": {k: k.capitalize() for k in housewindows.COLOURS},
}
for zone in ("facadeUpper", "facadePlinth", "facadeBasement"):
    OPTIONS[zone] = OPTIONS["facade"]
    OPTIONS[zone + "Colour"] = OPTIONS["facadeColour"]
OPTIONS.update(shopfront={**houseshopassets.SHOPFRONTS, "painted": "Original painted shop windows"},
               wallSign=houseshopassets.WALL_SIGNS, bladeSign=houseshopassets.BLADES)
for fitting in ("shopfront", "wallSign", "bladeSign"):
    OPTIONS[fitting + "Colour"] = OPTIONS["windowColour"]
SIGN_TEXT = {"wallSignText", "bladeSignText"}
NUMERIC_FIELDS = {"addedFloors", "windowDensity", "plinthHeight"}
ROOFS = {"rsl", "rsh", "rme", "rfl", *buildings.ROOF_SURFACES.values()}
WALLS = {"fac", "stu", "sid", "pnl", "mtw", "stw", "brw", *buildings.FACADE_SURFACES.values()}
BACKING = "openingpanel_"


def problems(edits):
    """Validate per-house overrides. An omitted or empty choice uses the source part. Pure."""
    seen = set()
    if not isinstance(edits, list):
        return "Select a house"
    for e in edits:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or e["id"] in seen or set(e) - {"id", "basement", "chimneyAt", "hiddenWindows", *NUMERIC_FIELDS, *SIGN_TEXT, *OPTIONS}:
            return "Each house needs a unique object ID"
        seen.add(e["id"])
        if "chimneyAt" in e:
            point = e["chimneyAt"]
            if (e.get("chimney") not in housechimneys.STYLES or not isinstance(point, list) or len(point) != 2 or
                    not all(type(v) in (float, int) and np.isfinite(v) for v in point)):
                return "Choose a chimney and a position on the roof"
        hidden = e.get("hiddenWindows", [])
        if not isinstance(hidden, list) or not all(isinstance(p, list) and len(p) == 3 and
                all(type(v) in (float, int) and np.isfinite(v) for v in p) for p in hidden):
            return "Invalid removed window position"
        count = e.get("addedFloors", 0)
        # One edit can replicate every facade mesh; bound its work before allocating the new storeys.
        if type(count) is not int or not 0 <= count <= 32:
            return "Choose between 0 and 32 additional floors"
        if "basement" in e and type(e["basement"]) is not bool:
            return "Invalid basement selection"
        plinth = e.get("plinthHeight", 0)
        if type(plinth) not in (int, float) or not np.isfinite(plinth) or plinth < 0:
            return "Choose a non-negative plinth height"
        density = e.get("windowDensity", 100)
        if type(density) not in (int, float) or not 0 <= density <= 100:
            return "Window density must be between 0 and 100 percent"
        for field, choices in OPTIONS.items():
            value = e.get(field, "")
            if not isinstance(value, str) or value and value not in choices:
                return f"Unknown house {field}"
        if e.get("windowColour") and e.get("windows") not in housewindows.STYLES:
            return "Choose a 3D window for the frame colour"
        if e.get("doorColour") and e.get("door") not in housewindows.DOORS:
            return "Choose a 3D door for the door colour"
        for field in SIGN_TEXT & e.keys():
            value = e[field]
            if not isinstance(value, str) or len(value) > 64 or (value and not value.isprintable()):
                return "Sign text must fit on one line of up to 64 characters"
        if e.get("shopfrontColour") and e.get("shopfront") not in houseshopassets.SHOPFRONTS:
            return "Choose a shop window for the frame colour"
    return None


def roof_mesh(ring, eave, params, form):
    """Build the selected roof over the retained ENU wall ring at eave height, in KN5 coordinates. Pure."""
    spec = buildings.Spec(**{**params, "ring": ring, "roof": form, "roof_mat": "roof", "facade": "wall",
                             "roof_height": params.get("roof_height") or None})
    mesh = buildings.Mesh()
    materials = {"roof": (0, (255,) * 4), "wall": (1, (255,) * 4)}
    roof_ring = buildings.mesh.drawn_ring(spec)
    buildings.mesh._roof(mesh, spec, roof_ring, eave, materials)
    if form != "flat":
        buildings.mesh._roof_eaves(mesh, roof_ring, 0, 0, materials["wall"])
        # A retained facade can step inside the new gable. Close the attic across the roof's whole base.
        floor = eave
        if form in ("dome", "onion", "spherical"):
            # The radial roof's horizontal apron already occupies the eave plane. Meet its soffit below.
            floor -= buildings.mesh.ROOF_EDGE_DEPTH_M
        mesh.poly([(*p, floor) for p in roof_ring[::-1]], [(.008, .997)] * len(roof_ring), materials["wall"])
    p, uv, tri, slots, _ = mesh.arrays()
    p = p[:, [0, 2, 1]] * [1, 1, -1]
    return [(kind, node.vertices, node.indices.reshape(-1, 3)) for i, kind in enumerate(("roof", "wall"))
            if (slots == i).any() for node in obj_to_kn5.mesh_nodes(kind, i, False, p, uv, tri[slots == i])]


@functools.lru_cache(maxsize=8)
def _stock(kind):
    return building_surfaces.texture(kind, (1., 1., 1.), 512)


@functools.lru_cache(maxsize=32)
def roof_texture(kind, colour):
    """The generator's original roof pattern with one of its regional roof colours. Pure."""
    from track import make_obj
    return make_obj.bld_texture(kind, ROOF_COLOURS[colour], False, 512)


@functools.lru_cache(maxsize=24)
def _facade_texture(facade, colour):
    from track import make_obj
    kind = FACADE_KINDS[facade]
    return make_obj.bld_texture(kind, FACADE_COLOURS.get(colour, (1., 1., 1.)), False, 512)


@functools.lru_cache(maxsize=2)
def _window_panel(style):
    if style == "barred":
        return _stock("utl").crop((0, 256, 256, 512))
    # A stock shopfront pane cropped below its awning.
    bounds = facades.shop_windows()[0]
    return facades.shopfront(Image.new("RGB", (facades.PX, facades.PX))).crop(bounds)


def _tint(image, colour, old_tint):
    ratio = np.array(FACADE_COLOURS[colour]) / np.maximum(old_tint, .01)
    return Image.fromarray(np.clip(np.asarray(image.convert("RGB")) * ratio, 0, 255).astype(np.uint8))


def sheet(source, facade, windows, colour="", old_tint=(1., 1., 1.)):
    """Change the wall repeat and window panels independently in the generator's residential UV bands. Pure."""
    source = source.convert("RGB").resize((facades.PX, facades.PX))
    if facade:
        result = _facade_texture(facade, colour).resize(source.size)
    else:
        result = _tint(source, colour, old_tint) if colour else source.copy()
    if windows in housewindows.STYLES:
        if not facade:
            for x, y, right, bottom, _ in facades.sheet_windows():
                # The first columns of every band are bare wall. Cover the painted shutters, sill and lintel.
                box = (x - 30, y - 15, right + 31, bottom + 15)
                bare = result.crop((4, box[1], 12, box[3]))
                result.paste(bare.resize((box[2] - box[0], bare.height)), box)
        return result
    draw = ImageDraw.Draw(result)
    for x, y, right, bottom, shutter in facades.sheet_windows():
        # Preserve frame, sill and any painted shutters when changing the wall behind them.
        box = (x - 8, y, right + 9, bottom + 13)
        if facade or colour:
            result.paste(source.crop(box), box)
            if shutter:
                for left in (x - 28, right + 4):
                    strip = (left, y, left + 25, bottom + 1)
                    sample = np.asarray(source.crop(strip), float)
                    green = (sample[:,:,1] > sample[:,:,0] * 1.3) & (sample[:,:,1] > sample[:,:,2] * 1.2)
                    result.paste(source.crop(strip), strip, Image.fromarray(green))
        if windows == "cross":
            facades._window(draw, x, y, right, bottom, False)
        elif windows:
            panel = _window_panel(windows)
            result.paste(panel.resize((right-x+1, bottom-y+1)), (x, y))
    return result


@functools.lru_cache(maxsize=3)
def _door(style):
    if style == "wood":
        x, y = propsmesh._cell_box(propsmesh.DOOR)
        return propsmesh.atlas().crop((x, y, x + propsmesh.CELL, y + propsmesh.CELL))
    left = 256 if style == "single" else 0
    return _stock("ent").crop((left, 0, left + 256, 256))


def _image(f, scan, slot, map_name="txDiffuse"):
    """Read a KN5 material map, including a draft image from the same scan."""
    material = scan["materials"][slot]
    name = next((name for key, _, name in material.maps if key == map_name), None)
    if not name:
        return Image.new("RGB", (1, 1), "white")
    raw = scan.get("wall_images", {}).get(name)
    if raw is None:
        _, offset, size = next(t for t in scan["textures"] if t[0] == name)
        f.seek(offset)
        raw = f.read(size)
    with Image.open(io.BytesIO(raw)) as img:
        return img.convert("RGBA" if map_name == "txDiffuse" and (material.alpha_tested or material.blend) else "RGB")


def _members(objects, target):
    """Find a listed house, its visible signs and door children. Pure."""
    tile, sep, number = target.rpartition("#")
    entry = objects.get(tile, {})
    if not sep or not number.isdigit() or int(number) >= len(entry.get("kinds", ())):
        raise ValueError("Select a generated house")
    root = int(number)
    if entry["kinds"][root] != "house" or not entry["faces"][root] or tile.startswith("instance_"):
        raise ValueError("Select a generated house")
    return tile, entry, root, [root, *(k for k, parent in enumerate(entry["parents"]) if parent == root)]


def _pieces(f, scan, entry, members):
    """Only vertices owned by each selected member, independent of neighbouring houses in merged meshes."""
    pieces = []
    for k in members:
        for i, first, count in entry["faces"][k]:
            info = scan["meshes"][i]
            vertices, faces = kn5.mesh_arrays(f, info)
            used, inv = np.unique(faces[first:first+count].ravel(), return_inverse=True)
            pieces.append((k, [i, first, count], vertices[used], inv.reshape(-1, 3).astype("<u2")))
    return pieces


def _family(scan, i):
    family = scan["materials"][scan["meshes"][i]["material"]].name.removeprefix(BACKING).split("_")[0]
    return "fac" if family == "windowwall" else family


def _roof_frame(scan, pieces, details, root):
    """Recover the generator's wall-top plane from its collision lid and the recorded drawn footprint. Pure."""
    ring = details.get("footprint")
    if not ring:
        return None
    params = details.get("parameters", {})
    ring = np.asarray(ring) * [1, -1]
    if buildings._area2(ring) < 0:
        ring = ring[::-1]
    ring = np.asarray(buildings.mesh.drawn_ring(buildings.Spec(ring=ring, **params)))
    tops = [v["pos"][:,1].max() for k, (i, _, _), v, _ in pieces
            if k == root and not scan["meshes"][i]["renderable"]]
    roof = [v["pos"][:,1] for k, (i, _, _), v, _ in pieces if k == root and _family(scan, i) in ROOFS]
    if not roof:
        return None
    if tops:
        return ring, max(tops)
    if params.get("roof") == "flat":
        return ring, max(float(y.max()) for y in roof)
    return None


def _finish(f, scan, slot, kind, edit):
    """Create the selected stock finish, keeping the source atlas for unchanged parts. Pure apart from reading f."""
    if kind == "door":
        return _door(edit["door"])
    if kind in ROOFS:
        return roof_texture(kind, edit["roofColour"])
    facade, colour = edit.get("facade"), edit.get("facadeColour")
    if kind != "fac" and facade:
        return _facade_texture(facade, colour)
    source = _image(f, scan, slot)
    name = scan["materials"][slot].name.split("_")
    index = int(name[1]) if len(name) > 1 and name[1].isdigit() else 0
    from track import make_obj
    palette = make_obj.BLD_PALETTES[kind]
    old = palette[index] if index < len(palette) else (1., 1., 1.)
    if kind == "fac":
        return sheet(source, facade, edit.get("windows"), colour, old)
    return _tint(source, colour, old)


def _material(f, scan, slot, kind, edit):
    source = scan["materials"][slot]
    if kind == "door":
        choices = (edit["door"],)
    elif kind in ROOFS:
        choices = (edit["roofColour"],)
    else:
        windows = edit.get("windows") if kind == "fac" else ""
        choices = (edit.get("facade") or "", edit.get("facadeColour") or "", windows or "")
    name = "_".join([source.name, "house", kind, *choices])
    if kind == "fac":
        # Both CSP and the Editor select the night mask by the last brightness digit of the facade material.
        family, _, level = source.name.rpartition("_")
        if edit.get("windows") in housewindows.STYLES:
            family = "windowwall_" + family.partition("_")[2]
            choices = (*choices[:2], "bare")
        elif edit.get("windows") and family.startswith("windowwall_"):
            family = "fac_" + family.partition("_")[2]
        name = f"{family}_house_{'_'.join(choices)}_{level}"
    for i, mat in enumerate(scan["materials"]):
        if mat.name == name:
            return i
    texture = name + ".dds"
    raw = dds_mipmaps(_finish(f, scan, slot, kind, edit).convert("RGB"), smallest=1)
    maps = [(key, n, texture if key == "txDiffuse" else old) for key, n, old in source.maps]
    scan["materials"].append(replace(source, name=name, maps=maps or [("txDiffuse", 0, texture)]))
    scan["textures"].append((texture, 0, len(raw)))
    scan["wall_images"][texture] = raw
    return len(scan["materials"]) - 1


def _panel_backing(scan, slot):
    """Keep the original quad and UVs as a mount, with the actual wall visible through it."""
    source = scan["materials"][slot]
    name = BACKING + source.name
    for i, material in enumerate(scan["materials"]):
        if material.name == name:
            return i
    texture = name + ".dds"
    raw = dds_mipmaps(Image.new("RGBA", (4, 4)), alpha=True, smallest=1)
    scan["materials"].append(kn5.Material(name, "ksPerPixelAT", 0, 1, 0,
                                          [("ksAlphaRef", .5, (0., 0.), (0., 0., 0.), (0., 0., 0., 0.))],
                                          [("txDiffuse", 0, texture)]))
    scan["textures"].append((texture, 0, len(raw)))
    scan["wall_images"][texture] = raw
    return len(scan["materials"]) - 1


def _window_panels(vertices, triangles):
    """Separate window quads use exactly one shifted WIN_UV crop; the underlying wall uses entire bays. Pure."""
    if not len(triangles):
        return np.zeros(0, bool)
    uv = vertices["uv"][triangles]
    lo, hi = uv.min(1), uv.max(1)
    u0, u1, v0, v1 = buildings.mesh.WIN_UV
    bay = np.rint((lo[:, 0] - u0) * 4) / 4
    return ((np.abs(lo[:, 0] - u0 - bay) < housewindows.UV_EPS) &
            (np.abs(hi[:, 0] - u1 - bay) < housewindows.UV_EPS) &
            (np.abs(lo[:, 1] + v1) < housewindows.UV_EPS) &
            (np.abs(hi[:, 1] + v0) < housewindows.UV_EPS))


def _append(scan, faces, info, slot, vertices, tri):
    if not len(tri):
        return
    used, inv = np.unique(tri.ravel(), return_inverse=True)
    v = vertices[used]
    centre = (v["pos"].min(0).astype(float) + v["pos"].max(0)) / 2
    number = len(scan["meshes"])
    prefix = info["name"].split("_")[0]
    scan["meshes"].append({**info, "name": f"{prefix}_bld_house_{number}", "copy": True, "vertices": len(v), "indices": inv.size,
                           "data": (v, inv.reshape(-1, 3).astype("<u2")), "material": slot, "center": centre.tolist(),
                           "radius": float(np.linalg.norm(v["pos"] - centre, axis=1).max())})
    faces.append([number, 0, len(tri)])


def _append_roof(f, scan, target, info, edit, v, tri, origin, flat_axis, *, new_shape=False):
    """Append the retained or replacement pitch with its material, tint and texture orientation."""
    slot = info["material"]
    current = houseroofs.baked_style(scan["materials"][slot])
    style = edit.get("roofMaterial") or current
    if style:
        slot = houseroofs.material(scan, slot, style, edit.get("roofColour"), ROOF_COLOURS)
        if new_shape or not current:
            for vertices, faces in houseroofs.projected(v, tri, origin, flat_axis):
                _append(scan, target, info, slot, vertices, faces)
            return
    elif edit.get("roofColour"):
        family = scan["materials"][slot].name.split("_")[0]
        slot = _material(f, scan, slot, family, edit)
    _append(scan, target, info, slot, v, tri)


def _roof_bottom(scan, pieces, root, eave, original):
    """Lowest edge of roof faces reaching the wall top, excluding lower porch roofs in the same material. Pure."""
    low = eave
    for k, (i, _, _), v, tri in pieces:
        if k == root and _family(scan, i) in ROOFS:
            y = v["pos"][tri, 1]
            main = y[y.max(1) >= np.nextafter(np.float32(eave), -np.float32(np.inf))]
            if len(main):
                low = min(low, main.min())
    trim = buildings.looks.CORNICE_DOWN_M if original == "flat" else buildings.mesh.ROOF_EDGE_DEPTH_M
    return np.nextafter(np.float32(low - trim), -np.float32(np.inf))


def _entry_panels(family, vertices, triangles, cls):
    """Faces sampling a personnel entrance within the public, industrial or shed atlas. Pure."""
    uv = vertices["uv"][triangles].mean(1) % 1
    if family == "ent":
        return uv[:, 1] < .5
    if family == "ind":
        return (uv[:, 0] < .5) & (uv[:, 1] >= .5)
    if family == "utl" and cls in ("shed", "hut", "cabin"):
        return (uv[:, 0] >= .5) & (uv[:, 1] < .5)
    return np.zeros(len(triangles), bool)


def _door_sites(scan, pieces, entry, root, cls):
    """Thresholds of door children and atlas personnel panels owned by the selected house. Pure."""
    sites = {}
    for k, (i, _, _), v, tri in pieces:
        if not scan["meshes"][i]["renderable"]:
            continue
        if entry["kinds"][k] != "door":
            if k != root:
                continue
            tri = tri[_entry_panels(_family(scan, i), v, tri, cls)]
        for matrix in housewindows.door_sites(v, tri):
            sites.setdefault(k, {})[tuple(matrix)] = matrix
    return {k: list(poses.values()) for k, poses in sites.items()}


# Three millimetres clears the coplanar wall while keeping paint behind the 1 cm window-model mount.
OPENING_OFFSET = .003


def _offset_openings(vertices, faces, distance):
    """Move atlas vertices along the wall's outside, independent of the triangle winding. Pure."""
    xyz, uv = vertices["pos"][faces].astype(float), vertices["uv"][faces].astype(float)
    uv_edges = uv[:, 1:] - uv[:, :1]
    handedness = np.linalg.det(uv_edges)
    direction = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]) * -np.sign(handedness)[:, None]
    direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-12)
    outward = np.zeros_like(vertices["pos"], dtype=float)
    for indices in faces.T:
        np.add.at(outward, indices, direction)
    outward /= np.maximum(np.linalg.norm(outward, axis=1, keepdims=True), 1e-12)
    raised = vertices.copy()
    raised["pos"] += distance * outward
    return raised


def _source_openings(scan, pieces):
    """Recover the generator's mounting plane from retained, raised strips after transfer. Pure."""
    for k, span, vertices, faces in pieces:
        info = scan["meshes"][span[0]]
        material = scan["materials"][info["material"]]
        if housefacades.is_openings(material):
            strip = faces[~_window_panels(vertices, faces)]
            if len(strip):
                vertices = _offset_openings(vertices, strip, -OPENING_OFFSET)
        yield k, span, vertices, faces


def _finish_zones(edit, upper, upper_level, ground, plinth_height, basement):
    """Height cuts and finishes from the bottom of the house to its gable. Pure."""
    def selected(key):
        return {**edit, "facade": edit.get(key) or edit.get("facade"),
                "facadeColour": edit.get(key + "Colour") or edit.get("facadeColour")}

    cuts = []
    if basement and ground is not None:
        cuts.append((ground, selected("facadeBasement")))
    if ground is not None and (edit.get("facadePlinth") or edit.get("facadePlinthColour")):
        cuts.append((ground + plinth_height, selected("facadePlinth")))
    if upper and upper_level is not None:
        cuts.append((upper_level, edit))
    return cuts, upper or edit


def _facade_layers(f, scan, target, info, slot, kind, v, tri, zones, origin):
    """Emit the shared wall finish for each vertical facade zone."""
    for finish, vertices, faces in housestoreys.finishes(v, tri, *zones):
        if not finish.get("facade") and (kind == "tmf" or "timber_framing" in scan["materials"][slot].name):
            finish = {**finish, "facade": "timber_framing"}
        material, vertices, faces = housefacades.layer(f, scan, slot, kind, finish, vertices, faces, origin)
        _append(scan, target, info, material, vertices, faces)


def _extend_shell(scan, pieces, entry, root, eave, ground, height, extra, basement, roof):
    """Insert complete wall courses, lifting the roof and collision lid together and keeping child entrances in place."""
    target = []
    lift = extra * height
    roof_edge = _roof_bottom(scan, pieces, root, eave, roof)
    for k, span, v, tri in pieces:
        if k != root:
            continue
        i = span[0]
        info = scan["meshes"][i]
        slot = info["material"]
        family = _family(scan, i)
        y = v["pos"][:, 1]
        if not info["renderable"]:
            collision = v.copy()
            top = y >= np.nextafter(np.float32(eave), -np.float32(np.inf))
            collision["pos"][top, 1] += lift
            if basement:
                low = ~top & (y <= np.float32(ground))
                collision["pos"][low, 1] = np.minimum(y[low], ground - height)
            batches = [(collision, tri)]
        else:
            at_roof = y[tri].min(1) >= roof_edge
            batches = []
            if at_roof.any():
                batches.append((housestoreys.shifted(v, lift), tri[at_roof]))
            body = tri[~at_roof]
            if family in WALLS:
                batches.extend(housestoreys.wall_extension(v, body, ground=ground, eave=eave,
                                                          height=height, extra=extra, basement=basement))
            elif len(body):
                batches.append((v, body))
        scan["wall_hidden"].append(span)
        for vertices, faces in batches:
            _append(scan, target, info, slot, vertices, faces)
    entry["faces"][root] = target


def _mounted_windows(f, scan, target, info, slot, edit, hidden, v, tri):
    """Emit the window artwork or its mounting faces and return the remaining wall substrate."""
    material = scan["materials"][slot]
    if material.name.startswith(BACKING):
        original = material.name.removeprefix(BACKING)
        slot = next(n for n, candidate in enumerate(scan["materials"]) if candidate.name == original)
    art = housefacades.openings(f, scan, slot, edit, hidden=hidden)
    if housefacades.is_openings(material):
        # A transferred mount keeps its atlas UVs and already has a separate wall behind it.
        _append(scan, target, info, art, v, tri)
        return slot, tri[:0]
    panel = _window_panels(v, tri)
    if panel.any():
        # Separate pane quads clear a full independent house wall, so only these quads need the artwork.
        _append(scan, target, info, art, v, tri[panel])
        tri = tri[~panel]
    if len(tri):
        _append(scan, target, info, art, _offset_openings(v, tri, OPENING_OFFSET), tri)
    return slot, tri


def _relocated_windows(f, scan, target, info, edit, layout):
    """Append re-spaced painted panes together by atlas material, preserving night-mask UVs."""
    groups = {}
    for slot, verts, faces in houserows.painted(layout):
        groups.setdefault(slot, []).append((verts, faces))
    for slot, panels in groups.items():
        material = housefacades.openings(f, scan, slot, edit, relocated=True)
        vertices = np.concatenate([v for v, _ in panels])
        offsets = np.cumsum([0, *(len(v) for v, _ in panels[:-1])])
        faces = np.vstack([tri.astype(np.intp) + offset for (_, tri), offset in zip(panels, offsets)])
        for batch, indices in modelmesh.pieces(vertices, faces):
            _append(scan, target, info, material, batch, indices)


def _fit_chimney(f, scan, spans, edit, details, origin):
    """Fit one selected chimney on the finished roof, keeping its pick relative to its owner after transfer."""
    style = edit.get("chimney") or details.get("chimney")
    roofs, kept, support = [], [], None
    for span in spans:
        i, first, count = span
        info = scan["meshes"][i]
        material = scan["materials"][info["material"]]
        if material.name.startswith(housechimneys.PREFIX):
            scan["wall_hidden"].append(span)
            continue
        kept.append(span)
        if info["renderable"] and _family(scan, i) in ROOFS:
            v, tri = kn5.mesh_arrays(f, info)
            roofs.append(v["pos"][tri[first:first+count]])
            support = info
    if style in housechimneys.STYLES:
        centre = np.asarray(origin)[[0, 2]]
        anchor = edit.get("chimneyAt", details.get("chimneyAt"))
        scale = details.get("chimneyScale", 1.)
        position = housechimneys.seat(np.concatenate(roofs) if roofs else [], centre + anchor if anchor is not None else None, scale)
        if position is None:
            raise ValueError("This roof has no space for a chimney")
        info = {**support, "name": "nocol_bld_chimney"}
        for role, v, tri in housechimneys.geometry(style, position, scale):
            _append(scan, kept, info, housechimneys.material(scan, role), v, tri)
        details.update(chimney=style, chimneyAt=(np.array(position)[[0, 2]] - centre).tolist())
    else:
        for key in ("chimney", "chimneyAt", "chimneyScale"):
            details.pop(key, None)
    return kept


def _house(f, scan, objects, edit):
    tile, entry, root, members = _members(objects, edit["id"])
    pieces = _pieces(f, scan, entry, members)
    details = entry.get("details", [{}] * len(entry["kinds"]))[root]
    frame = _roof_frame(scan, pieces, details, root)
    roof_info = wall_info = None
    families = {_family(scan, i) for k, (i, _, _), _, _ in pieces if k == root and scan["meshes"][i]["renderable"]}
    options = {k: dict(v) for k, v in OPTIONS.items()}
    params = details.get("parameters", {})
    floors, height = params.get("floors"), params.get("floor_h")
    structured = bool(frame and families.intersection(WALLS) and type(floors) is int and floors > 0
                      and isinstance(height, (float, int)) and np.isfinite(height) and height > 0)
    ground = float(frame[1]) - floors * height if structured else None
    source_basement = details.get("basement", False)
    basement = source_basement or edit.get("basement", False)
    source_plinth = details.get("plinthHeight", min(.45, height) if structured else .45)
    plinth = edit.get("plinthHeight", source_plinth)
    extra = edit.get("addedFloors", 0)
    new_basement = basement and not source_basement
    if not structured and (extra or new_basement or "plinthHeight" in edit):
        raise ValueError("This building has no recorded storey height")
    if structured and plinth > height:
        raise ValueError("The plinth must fit within the ground floor")
    if extra or new_basement:
        _extend_shell(scan, pieces, entry, root, frame[1], ground, height, extra, new_basement, params.get("roof"))
        pieces = _pieces(f, scan, entry, members)
        frame = (frame[0], float(frame[1]) + extra * height)
        details = {**details, "parameters": {**params, "floors": floors + extra,
                   "height": params.get("height", floors * height) + extra * height}}
        if new_basement:
            details["basement"] = True
    if "plinthHeight" in edit:
        details = {**details, "plinthHeight": plinth}
    if not structured:
        options["facadePlinth"] = options["facadePlinthColour"] = {}
    if not (structured and basement):
        options["facadeBasement"] = options["facadeBasementColour"] = {}
    flat_axis = (1., 0., 0.)
    if not frame:
        options["roof"] = {}
    else:
        ring, eave = frame
        _, axis, half_a, half_b = buildings.oriented_box(ring)
        flat_axis = (axis[0], 0., -axis[1])
        # Same footprint requirement as the planner: a pitched box on an L-shaped house would cover its courtyard.
        if abs(buildings._area2(ring)) / (8 * half_a * half_b) < .8:
            options["roof"] = {"flat": "Flat"}
    if "fac" not in families:
        options["windows"] = {}
    floor = None
    if frame and edit.get("roof"):
        floor = _roof_bottom(scan, pieces, root, eave, details.get("parameters", {}).get("roof"))
    style = edit.get("windows")
    cls = details.get("parameters", {}).get("cls")
    entrances = _door_sites(scan, pieces, entry, root, cls)
    original_density = details.get("windowDensity", 100)
    percent = edit.get("windowDensity", original_density)
    hidden = edit.get("hiddenWindows", details.get("hiddenWindows", []))
    reflow = percent < 100 or bool(hidden)
    binding = scan["house_windows"].get(edit["id"], {})
    active_style = style or binding.get("model") or details.get("paintedWindows")
    window_edit = {**edit, "windows": active_style}
    layer_change = edit.get("facade") or edit.get("facadeColour") or edit.get("facadeUpper") or edit.get("facadeUpperColour")
    wall_materials = [scan["materials"][scan["meshes"][i]["material"]] for k, (i, _, _), _, _ in pieces if k == root]
    source_layers = any(housefacades.is_openings(mat) or housefacades.is_base(mat) for mat in wall_materials)
    layered = (edit.get("facade") in housefacades.STYLES or edit.get("facadeUpper") or edit.get("facadeUpperColour")
               or "windowDensity" in edit or "hiddenWindows" in edit or (source_layers and (layer_change or style or edit.get("roof"))))
    lower_change = any(edit.get(k) for k in ("facadePlinth", "facadePlinthColour", "facadeBasement", "facadeBasementColour"))
    layered = layered or lower_change or ((extra or new_basement) and (binding or reflow))
    timber = ("timber_framing" in edit.values() or any(
        m.name.startswith("tmf_") or "timber_framing" in m.name or housefacades.is_timber_infill(m)
        for m in wall_materials))
    layered = layered or timber
    layout = []
    if "fac" in families and (scan.get("house_preview") or active_style in housewindows.STYLES or layered):
        layout = houserows.layouts(scan, _source_openings(scan, pieces), root, entrances, floor)
        if not layout:
            options["windows"] = {k: v for k, v in options["windows"].items() if k not in housewindows.STYLES}
    if not layout and "windowDensity" in edit and percent != 100:
        raise ValueError("This house has no editable window rows")
    level = housestoreys.upper_start(details.get("parameters", {}), frame[1] if frame else None)
    if level is None or not families.intersection(WALLS):
        options["facadeUpper"] = {}
        options["facadeUpperColour"] = {}
    upper_edit = None
    if edit.get("facadeUpper") or edit.get("facadeUpperColour"):
        upper_edit = {**edit, "facade": edit.get("facadeUpper") or edit.get("facade"),
                      "facadeColour": edit.get("facadeUpperColour") or edit.get("facadeColour")}
    zones = _finish_zones(edit, upper_edit, level, ground, plinth, basement)
    at = entry["at"][root] if "at" in entry else (0., 0., 0.)
    if style == "alpine":
        options["windowColour"] = {key: f"{key.capitalize()} / {shutter.lower()}"
                                   for key, (shutter, _) in housewindows.SHUTTER_PAINTS.items()}
    elif style not in housewindows.STYLES:
        options["windowColour"] = {}
    if not families.intersection(WALLS):
        options["facade"] = {}
        options["facadeColour"] = {}
    if not families.intersection(ROOFS):
        options["roofMaterial"] = options["roofColour"] = {}
        options["chimney"] = {}
    door = edit.get("door")
    if not entrances:
        options["door"] = {}
    if door not in housewindows.DOORS:
        options["doorColour"] = {}
    board_sites = houseboards.sites(scan, pieces, entry, root, details, ground)
    houseboards.options(options, board_sites, edit)
    for kind in houseboards.KINDS:
        if kind + "Text" in edit and not (kind in board_sites and (edit.get(kind) or board_sites[kind].style)):
            raise ValueError("Choose a sign for the lettering")
    shop_style = edit.get("shopfront")
    shop_key = edit["id"] + "/shop"
    saved_shop = scan["house_windows"].get(shop_key, {})
    shop_sites = houseshopfronts.sites(scan, pieces, root) if families.intersection({"shp", "shopwall"}) else []
    if not shop_sites:
        options["shopfront"] = options["shopfrontColour"] = {}
    else:
        if not saved_shop and "shopwall" not in families:
            options["shopfront"].pop("painted")
        if (shop_style or saved_shop.get("model")) not in houseshopassets.SHOPFRONTS:
            options["shopfrontColour"] = {}
    for key, choices in options.items():
        if edit.get(key) and edit[key] not in choices:
            raise ValueError(f"This house has no editable {key} of that type")
    if scan.get("house_preview"):
        options.update(houseboards.source_options(board_sites, edit))
        if saved_shop:
            options["sourceShopfront"] = saved_shop["model"]
        options["sourceWindowDensity"] = original_density
        options["blenderFacades"] = list(housefacades.STYLES)
        if structured:
            options.update(sourceFloors=floors, floorHeight=height, sourceBasement=source_basement,
                           sourcePlinthHeight=source_plinth)
    pairs = houserows.placements(layout, percent, entrances)
    addresses, visible = houserows.selection(pairs, at, hidden)
    layout = [pairs[i][1] for i in visible]
    if scan.get("house_preview"):
        options["sourceHiddenCount"] = len(details.get("hiddenWindows", []))
        options["hiddenCount"] = len(hidden)
        scan["house_picks"] = []
        scan["house_removed"] = hidden
        for i in visible:
            raw, _, _, pane = pairs[i][1]
            local = raw.copy()
            local[12:15] = np.asarray(raw[12:15]) - at
            scan["house_picks"].append({"address": addresses[i], "matrix": local,
                                        "bounds": housewindows.bounds(active_style, pane)})
    if not (any(edit.get(key) for key in OPTIONS) or (NUMERIC_FIELDS | SIGN_TEXT) & edit.keys() or new_basement or "hiddenWindows" in edit):
        return options
    if shop_style == "painted":
        scan["house_windows"].pop(shop_key, None)
    elif shop_style:
        paint = edit.get("shopfrontColour", saved_shop.get("colour", "") if shop_style == saved_shop.get("model") else "")
        scan["house_windows"][shop_key] = {**housewindows.binding(shop_style, paint, None, shop_sites), "owner": edit["id"]}
    if active_style in housewindows.STYLES and (style or layered):
        seed = details.get("parameters", {}).get("seed", edit["id"])
        previous_colour = binding.get("colour", "") if active_style == binding.get("model") else ""
        colour = edit.get("windowColour", previous_colour)
        sites = [(site[0], site[1]) for _, site in pairs]
        binding = housewindows.binding(active_style, colour, seed, sites)
        for key in ("matrices", "lit", "variants"):
            binding[key] = [binding[key][i] for i in visible]
        scan["house_windows"][edit["id"]] = binding
    elif style:
        scan["house_windows"].pop(edit["id"], None)
    if door:
        for k in members:
            owner = f"{tile}#{k}"
            key = owner + "/door"
            scan["house_windows"].pop(key, None)
            if door in housewindows.DOORS and k in entrances:
                poses = entrances[k]
                scan["house_windows"][key] = {
                    "owner": owner, "model": door, "colour": edit.get("doorColour", ""),
                    "matrices": poses, "lit": [housewindows.glazed(door)] * len(poses)}
    rewritten = {k: [] for k in members}
    atlas_info = None
    for k, span, v, tri in pieces:
        i = span[0]
        info = scan["meshes"][i]
        slot = info["material"]
        family = _family(scan, i)
        change = False
        backing = scan["materials"][slot].name
        if shop_style and k == root and info["renderable"] and family in {"shp", "shopwall"}:
            slot, v = houseshopfronts.surface(scan, slot, v, original=shop_style == "painted")
            change = slot != info["material"]
        if layered and k == root and housefacades.is_timber_beam(scan["materials"][slot]):
            scan["wall_hidden"].append(span)
            continue
        if layered and k == root and info["renderable"] and family in WALLS:
            scan["wall_hidden"].append(span)
            mat = scan["materials"][slot]
            if housefacades.is_relocated(mat):
                continue
            if floor is not None:
                tri = tri[v["pos"][tri, 1].min(1) < floor]
            if not len(tri):
                continue
            if family == "fac":
                atlas_info = info
                hide_paint = active_style in housewindows.STYLES or reflow
                slot, tri = _mounted_windows(f, scan, rewritten[k], info, slot, window_edit, hide_paint, v, tri)
                if not len(tri):
                    continue
            if wall_info is None or family != "fac":
                wall_info = info
            _facade_layers(f, scan, rewritten[k], info, slot, family, v, tri, zones, at)
            continue
        if backing.startswith(BACKING):
            requested = style if family == "fac" else door
            if not requested or requested in housewindows.STYLES or requested in housewindows.DOORS:
                # The hidden panel follows moves and remains the mounting surface after transfer.
                keep = v["pos"][tri, 1].min(1) < floor if k == root and floor is not None else None
                if keep is None or keep.all():
                    rewritten[k].append(span)
                else:
                    scan["wall_hidden"].append(span)
                    _append(scan, rewritten[k], info, slot, v, tri[keep])
                continue
            original = backing.removeprefix(BACKING)
            slot = next(n for n, material in enumerate(scan["materials"]) if material.name == original)
            change = True
        if info["renderable"]:
            mask = None
            if k == root and family == "fac" and style in housewindows.STYLES:
                mask = _window_panels(v, tri)
            elif door in housewindows.DOORS and entry["kinds"][k] == "door":
                mask = np.ones(len(tri), bool)
            elif door in housewindows.DOORS and k == root:
                mask = _entry_panels(family, v, tri, cls)
            if mask is not None and mask.any():
                mounted = mask if floor is None or k != root else mask & (v["pos"][tri, 1].min(1) < floor)
                _append(scan, rewritten[k], info, _panel_backing(scan, slot), v, tri[mounted])
                tri, change = tri[~mask], True
                if not len(tri):
                    scan["wall_hidden"].append(span)
                    continue
        if info["renderable"] and k == root:
            if family in WALLS:
                if wall_info is None or family != "fac":
                    wall_info = info
                if edit.get("facade") or edit.get("facadeColour") or (edit.get("windows") and family == "fac"):
                    slot = _material(f, scan, slot, family, edit)
                    change = True
            if edit.get("roof"):
                if family in ROOFS:
                    roof_info = info
                # Roof caps, fascia and equipment sit above the eave. Full storey wall triangles start below it.
                keep = v["pos"][tri, 1].min(1) < floor
                if not keep.all():
                    tri, change = tri[keep], True
            if family in ROOFS and (edit.get("roofColour") or edit.get("roofMaterial")):
                scan["wall_hidden"].append(span)
                if len(tri):
                    _append_roof(f, scan, rewritten[k], info, edit, v, tri, at, flat_axis)
                continue
        if door and door not in housewindows.DOORS and info["renderable"] and entry["kinds"][k] == "door":
            # A generated residential door is a panel, including both windings, within the furniture atlas.
            uv = v["uv"]
            uv[:] = (uv - uv.min(0)) / np.maximum(np.ptp(uv, axis=0), 1e-8)
            slot = _material(f, scan, slot, "door", edit)
            change = True
        if door and door not in housewindows.DOORS and family in {"ent", "ind", "utl"} and k == root:
            # Personnel and public entries occupy the top two cells. Keep fire-engine gates in the lower row.
            choose = _entry_panels(family, v, tri, cls)
            if choose.any():
                panel = v.copy()
                panel["uv"] = (panel["uv"] * 2) % 1
                _append(scan, rewritten[k], info, _material(f, scan, slot, "door", edit), panel, tri[choose])
                tri, change = tri[~choose], True
        if change:
            scan["wall_hidden"].append(span)
            _append(scan, rewritten[k], info, slot, v, tri)
        else:
            rewritten[k].append(span)
    if layered and reflow and active_style not in housewindows.STYLES and atlas_info:
        _relocated_windows(f, scan, rewritten[root], atlas_info, window_edit, layout)
    details = dict(details)
    if "hiddenWindows" in edit:
        if hidden:
            details["hiddenWindows"] = hidden
        else:
            details.pop("hiddenWindows", None)
    if "windowDensity" in edit:
        if percent == 100:
            details.pop("windowDensity", None)
        else:
            details["windowDensity"] = percent
    if style:
        if style in housewindows.STYLES:
            details.pop("paintedWindows", None)
        else:
            details["paintedWindows"] = style
    if edit.get("roof"):
        for kind, v, tri in roof_mesh(ring, eave, details.get("parameters", {}), edit["roof"]):
            info = roof_info if kind == "roof" else wall_info or roof_info
            slot = info["material"]
            if kind == "roof":
                _append_roof(f, scan, rewritten[root], info, edit, v, tri, at, flat_axis, new_shape=True)
                continue
            if kind == "wall" and layered and wall_info:
                family = scan["materials"][slot].name.split("_")[0]
                _facade_layers(f, scan, rewritten[root], info, slot, "fac" if family == "windowwall" else family,
                               v, tri, zones, at)
                continue
            if kind == "wall" and wall_info and (edit.get("facade") or edit.get("facadeColour")):
                family = scan["materials"][slot].name.split("_")[0]
                slot = _material(f, scan, slot, "fac" if family == "windowwall" else family, edit)
            _append(scan, rewritten[root], info, slot, v, tri)
        # On transferred tracks the baked shell becomes the source for subsequent edits.
        details.update(footprint=(ring * [1, -1]).tolist(), parameters={**details["parameters"], "roof": edit["roof"]})
    if timber and layered:
        from app import housetimber
        walls = []
        timber_info = None
        for i, first, count in rewritten[root]:
            info = scan["meshes"][i]
            if info["renderable"] and housefacades.is_timber_infill(scan["materials"][info["material"]]):
                v, tri = kn5.mesh_arrays(f, info)
                walls.append((v, tri[first:first + count]))
                timber_info = info
        if walls:
            levels = ([ground + n * height for n in range(-int(basement), floors + extra + 1)]
                      if structured else [])
            beam_info = {**timber_info, "name": "nocol_bld_timber"}
            beam_slot = housefacades.timber_beams(scan)
            for v, tri in housetimber.from_faces(walls, levels, layout, entrances, active_style):
                _append(scan, rewritten[root], beam_info, beam_slot, v, tri)
    if edit.get("chimney") or (details.get("chimney") and (extra or edit.get("roof"))):
        rewritten[root] = _fit_chimney(f, scan, rewritten[root], edit, details, at)
    houseboards.apply(scan, rewritten, pieces, board_sites, edit, details, _append)
    entry["details"][root] = details
    for k, spans in rewritten.items():
        entry["faces"][k] = spans
    return options


def _anchor(f, scan, spans, door_child):
    """Reference a retained facade triangle whose displayed position follows the house's edits."""
    for i, first, count in spans:
        info = scan["meshes"][i]
        if not info["renderable"] or (not door_child and _family(scan, i) not in WALLS | {"shp", "shopwall"}):
            continue
        vertices, faces = kn5.mesh_arrays(f, info)
        p = vertices["pos"][faces[first:first+count]]
        areas = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        if len(areas) and areas.max() > 0:
            j = int(areas.argmax())
            return {"mesh": i, "face": first + j, "points": p[j].tolist()}


def extend(path, scan, objects, edits, *, preview=False):
    """Extend the scan with edited house triangles and preserve each member's ownership and collision."""
    windows = housewindowbank.bindings(objects)
    if not edits and not windows:
        return scan, objects
    if wrong := problems(edits):
        raise ValueError(wrong)
    out = {**scan, **{k: list(scan.get(k, [])) for k in ("meshes", "materials", "textures", "wall_hidden")},
           "wall_images": dict(scan.get("wall_images", {})), "house_windows": windows, "house_preview": preview}
    listed = dict(objects)
    with open(path, "rb") as f:
        for edit in edits:
            tile = edit["id"].rpartition("#")[0]
            if tile in objects and listed[tile] is objects[tile]:
                entry = objects[tile]
                listed[tile] = {**entry, "faces": list(entry["faces"]),
                                "details": list(entry.get("details", [{}] * len(entry["kinds"])))}
            options = _house(f, out, listed, edit)
        if not preview:
            for owner, row in windows.items():
                tile, _, number = row.get("owner", owner).rpartition("#")
                entry, k = listed[tile], int(number)
                row["anchor"] = _anchor(f, out, entry["faces"][k], entry["kinds"][k] == "door")
                if row.get("colour") in housewindows.COLOURS:
                    row["frameColour"] = housewindows.COLOURS[row["colour"]]
                    if row["model"] in housewindows.SHUTTERS:
                        row["shutterColour"] = housewindows.SHUTTER_COLOURS[row["colour"]]
                    if row["model"] in housewindows.TRIMMED_DOORS:
                        row["trimColour"] = housewindows.DOOR_TRIM_COLOURS[row["colour"]]
    out["copy_key"] = hashlib.sha256(json.dumps([scan.get("copy_key"), edits], sort_keys=True).encode()).hexdigest()
    out["house_tiles"] = {edit["id"].rpartition("#")[0] for edit in edits}
    if preview:
        out["house_options"] = options
    return out, listed


def _preview_material(f, scan, slot, images, cache):
    """Describe the KN5 surface in glTF and append each shared preview image once."""
    from app import trackview
    material = scan["materials"][slot]
    maps = {key: filename for key, _, filename in material.maps}

    def texture(role):
        key = (role, maps.get(role), bool(material.alpha_tested or material.blend) if role == "txDiffuse" else False)
        if key not in cache:
            image = _image(f, scan, slot, role)
            image.thumbnail((1024, 1024))
            if role == "txNormal":
                # Kunos builds B as cross(T,N), glTF uses cross(N,T) in these upright facade UVs.
                red, green, blue = image.split()
                image = Image.merge("RGB", (red, green.point(lambda v: 255 - v), blue))
            cache[key] = len(images)
            images.append(image)
        return {"index": cache[key]}

    descriptor = trackview._material(material)
    tinted = "facade_tint" in descriptor
    pbr = {"baseColorTexture": texture("txDetail" if tinted else "txDiffuse"), "metallicFactor": 0.}
    if tinted:
        pbr["baseColorFactor"] = [*descriptor["facade_tint"], 1.]
    result = {"doubleSided": True, "pbrMetallicRoughness": pbr}
    if descriptor.get("normal_texture"):
        result["normalTexture"] = texture("txNormal")
    if material.alpha_tested:
        result["alphaMode"] = "MASK"
    return result


def preview(ac, name, revision, edit):
    """A textured GLB of the selected house including signs and doors, before committing any changes."""
    from app import builtinobjects, trackcopies, trackedits, trackview
    path, source = trackview._scan_of(ac, name, revision)
    stored = trackedits.load(ac, name)
    if stored["base"] != revision:
        raise trackedits.Conflict(name)
    scan, listed = trackcopies.build(path, source, trackview.list_of(path), stored["copies"])
    scan, listed = extend(path, scan, listed, [edit], preview=True)
    tile, entry, root, members = _members(listed, edit["id"])
    parts, images, image_cache = [], [], {}
    with open(path, "rb") as f:
        for owner, (i, _, _), v, tri in _pieces(f, scan, entry, members):
            info = scan["meshes"][i]
            if not info["renderable"]:
                continue
            slot = info["material"]
            mat = _preview_material(f, scan, slot, images, image_cache)
            if owner == root and _family(scan, i) in ROOFS:
                mat = {**mat, "extras": {"houseRoof": True}}
            parts.append((v["pos"] - entry["at"][root], v["uv"], tri, mat, v["normal"]))
    if not parts:
        raise ValueError("The house has no visible geometry")
    instances = []
    for key in [edit["id"], edit["id"] + "/shop", *(f"{tile}#{k}/door" for k in members)]:
        row = scan.get("house_windows", {}).get(key)
        if not row:
            continue
        matrices = np.array(row["matrices"]).reshape(-1, 16)
        matrices[:, 12:15] -= entry["at"][root]
        variants = row.get("variants", [row["model"]] * len(matrices))
        if key == edit["id"]:
            picks = {tuple(np.round(pick["matrix"][12:15], 3)): pick for pick in scan["house_picks"]}
            for matrix, variant in zip(matrices, variants):
                pick = picks.get(tuple(np.round(matrix[12:15], 3)))
                if pick is not None:
                    pick["bounds"] = housewindows.bounds(variant, 0)
        for variant in dict.fromkeys(variants):
            selected = matrices[np.array(variants) == variant]
            instances.append((housewindows.preview_parts(variant, row["colour"]), selected.tolist()))
    extras = {"windowPicks": scan["house_picks"], "hiddenWindows": scan["house_removed"]}
    return builtinobjects._glb(parts, images, extras, instances=instances), scan["house_options"]
