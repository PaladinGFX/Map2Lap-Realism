"""Mount interchangeable Blender signs on a generated building and recover existing KN5 sign lettering."""
from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import exitsigns
from app import housefacades, housewindows, modeldata, modelimport, modelmesh
from scenery import houseshopassets as assets
from track import kn5, textures


KINDS = {"wallSign": assets.WALL_SIGNS, "bladeSign": assets.BLADES}
UP = np.array([0., 1., 0.])
PREFIX = "m2l_board_"


@dataclass
class Site:
    owner: int
    spans: list
    pose: np.ndarray
    text: str
    style: str = ""
    colour: str = ""


@lru_cache(maxsize=1)
def _glyph_boxes():
    """Rounded UV bounds of original guide-sign glyphs, at the OBJ exporter's precision. Pure."""
    return {tuple(np.rint(np.asarray(g["uv"]) * 10000).astype(int)): ch
            for ch, g in exitsigns.lettering()["glyphs"].items()}


def read_letters(parts, normal, vertical):
    """Recover one readable face of a generated name, including the advances at word spaces. Pure."""
    glyphs = exitsigns.lettering()["glyphs"]
    right = np.cross(UP, normal)
    letters = {}
    for vertices, faces in parts:
        for tri in faces:
            if vertices["normal"][tri[0]] @ normal < .9:
                continue
            uv = vertices["uv"][tri] * [1, -1]
            bounds = np.r_[uv.min(0), uv.max(0)]
            ch = _glyph_boxes().get(tuple(np.rint(bounds * 10000).astype(int)))
            if not ch:
                continue
            pos = vertices["pos"][tri].astype(float)
            g = glyphs[ch]
            l, t, _, b = g["bbox"]
            scale = np.ptp(pos[:, 1]) / max(b - t, 1)
            start = (pos @ right).min() - l * scale
            # Both triangle halves include the rectangle's full bounds; millimetres are the OBJ's precision.
            key = (round(start, 3), round(pos[:, 1].min(), 3), ch)
            letters[key] = (start, pos[:, 1].mean(), ch, scale)
    result = []
    end = None
    for start, _, ch, scale in sorted(letters.values(), key=lambda row: -row[1] if vertical else row[0]):
        if not vertical and end is not None and start - end > glyphs[" "]["advance"] * scale / 2:
            result.append(" ")
        result.append(ch)
        end = start + glyphs[ch]["advance"] * scale
    return "".join(result)


def _walls(footprint):
    """Return each recorded footprint edge, its length, direction and outward horizontal normal. Pure."""
    ring = np.asarray(footprint, dtype=float)
    if len(ring) < 3:
        return []
    delta = np.roll(ring, -1, axis=0) - ring
    winding = np.sign(np.sum(ring[:, 0] * delta[:, 1] - ring[:, 1] * delta[:, 0]))
    walls = []
    for a, d in zip(ring, delta):
        length = np.linalg.norm(d)
        if length and winding:
            along = d / length
            walls.append((a, along, length, winding * np.array([along[1], -along[0]])))
    return walls


def _nearest(walls, point):
    """Nearest point on an actual wall segment and its signed outward direction. Pure."""
    def projected(wall):
        a, d, length, _ = wall
        hit = a + np.clip((point - a) @ d, 0., length) * d
        return float(np.linalg.norm(hit - point)), hit
    wall = min(walls, key=lambda w: projected(w)[0])
    return wall, projected(wall)[1]


def _pose(xz, y, outward):
    normal = np.array([outward[0], 0., outward[1]])
    return np.vstack([np.cross(UP, normal), UP, normal, [xz[0], y, xz[1]]])


def _native_site(walls, child, parts):
    """Locate a generated wall panel or two-sided hotel blade using its box and glyph planes. Pure."""
    bodies = [v["pos"] for name, _, v, _ in parts if name.startswith("fac_")]
    if not bodies:
        return None
    points = np.vstack(bodies)
    centre = (points.min(0).astype(float) + points.max(0)) / 2
    wall, hit = _nearest(walls, centre[[0, 2]])
    _, along, _, outward = wall
    on_wall = np.ptp(points[:, [0, 2]] @ along) > np.ptp(points[:, [0, 2]] @ outward)
    glyphs = [(v, t) for name, _, v, t in parts if name.startswith("bne_guide_letters")]
    if on_wall:
        normal = [outward[0], 0., outward[1]]
        text = read_letters(glyphs, normal, False)
        kind = "wallSign"
    else:
        # A generator hotel blade carries several stacked letters. Pharmacy crosses and solitary A symbols stay separate.
        normal = [along[0], 0., along[1]]
        text = read_letters(glyphs, normal, True)
        if len(text) < 2:
            return None
        kind = "bladeSign"
    return kind, Site(child, [span for _, span, _, _ in parts], _pose(hit, centre[1], outward), text)


def _saved_pose(style, vertices, faces):
    """Recover a rigid (possibly scaled) sign mount from its positive-face print UVs after a track transfer. Pure."""
    width, height, cy, cz, side = assets.LETTER_AREAS[style]
    tri = faces[0]
    uv, pos = vertices["uv"][tri].astype(float), vertices["pos"][tri].astype(float)
    right, down = np.linalg.solve(uv[1:] - uv[0], pos[1:] - pos[0])
    centre = pos[0] + (np.array([.5, .5]) - uv[0]) @ np.stack([right, down])
    right /= width
    up = -down / height
    normal = np.cross(right, up)
    normal *= np.linalg.norm(up) / np.linalg.norm(normal)
    x, z = (normal, -right) if side else (right, normal)
    return np.vstack((x, up, z, centre - cy * up - cz * z - side * x))


def sites(scan, pieces, entry, root, details, ground):
    """Read retained signs and their mounting walls, including their generator names on pre-editor tracks. Pure."""
    walls = _walls(details.get("footprint", ()))
    result, native = {}, {}
    edited = details.get("buildingSigns", {})
    by_kind = {key: [] for key in KINDS}
    shop = []
    for owner, span, v, t in pieces:
        info = scan["meshes"][span[0]]
        name = scan["materials"][info["material"]].name
        if name.startswith(PREFIX):
            kind = name[len(PREFIX):].split("_", 1)[0]
            if kind in by_kind:
                by_kind[kind].append((owner, name, span, v, t))
        elif entry["kinds"][owner] == "house sign":
            native.setdefault(owner, []).append((name, span, v, t))
        elif owner == root and name.startswith(("shp_", "shopwall_shp_")) and len(t):
            triangles = v["pos"][t].astype(float)
            areas = np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1)
            largest = areas.argmax()
            shop.append((areas[largest], triangles[largest].mean(0)))
    for kind, parts in by_kind.items():
        state = edited.get(kind, {})
        for owner, name, _, v, t in parts:
            if name.startswith(PREFIX + kind + "_ink_") and state.get("style") in KINDS[kind]:
                result[kind] = Site(owner, [p[2] for p in parts], _saved_pose(state["style"], v, t),
                                    state["text"], state["style"], state["colour"])
                break
    if not walls:
        return result
    for owner, rows in native.items():
        found = _native_site(walls, owner, rows)
        if found:
            kind, site = found
            if kind not in result or (not result[kind].style and not result[kind].text and site.text):
                result[kind] = site
    if ground is None:
        return result
    # Prefer the same street frontage as the original sign or shop window. Otherwise use the longest recorded wall.
    wall = max(walls, key=lambda w: w[2])
    if result:
        wall, _ = _nearest(walls, next(iter(result.values())).pose[3, [0, 2]])
    elif shop:
        _, centre = max(shop, key=lambda pair: pair[0])
        wall, _ = _nearest(walls, centre[[0, 2]])
    a, d, length, normal = wall
    height = details["parameters"]["floor_h"]
    centre_y = ground + height - .35
    for kind in KINDS:
        if kind in result:
            continue
        along = length / 2 if kind == "wallSign" else length * .12
        if kind == "bladeSign" and details["parameters"].get("floors", 1) > 1:
            y = ground + height + 1.15
        else:
            y = centre_y
        text = details.get("name", "") if kind == "wallSign" else (
            "HOTEL" if details["parameters"].get("cls") == "hotel" else "")
        result[kind] = Site(root, [], _pose(a + along * d, y, normal), text)
    return result


def options(choices, mounts, edit):
    """Expose only the parts that can be fitted and colours whose models can be painted."""
    for kind in KINDS:
        if kind not in mounts:
            choices[kind] = {}
        if kind not in mounts or not (edit.get(kind) or mounts[kind].style):
            choices[kind + "Colour"] = {}


def _default_text(kind, mounts, edit):
    """The source inscription for the selected style, including an inn hanging its wall name outside. Pure."""
    site = mounts[kind]
    if kind == "bladeSign" and edit.get(kind) == "blade_inn" and not site.style:
        wall = mounts.get("wallSign")
        if wall is not None:
            return edit.get("wallSignText", wall.text) or site.text
    if kind == "bladeSign" and edit.get(kind) == "blade_hotel" and not site.style:
        return site.text or "HOTEL"
    return site.text


def source_options(mounts, edit):
    """Initial lettering, colour and model for a house reopened from a saved track. Pure."""
    result = {}
    for kind, site in mounts.items():
        key = "source" + kind[0].upper() + kind[1:]
        result.update({key: site.style, key + "Text": _default_text(kind, mounts, edit), key + "Colour": site.colour})
    return result


@lru_cache(maxsize=64)
def _body(kind, style, colour):
    """Load Blender geometry and its native paint recipes once per style and colour."""
    raw = assets.path(style).read_bytes()
    if colour:
        doc, _ = modeldata._chunks(raw)
        rgb = np.array(list(bytes.fromhex(housewindows.COLOURS[colour][1:]))) / 255.
        for mat in doc["materials"]:
            if mat["name"] == "board":
                mat["pbrMetallicRoughness"]["baseColorFactor"] = [*modelimport._to_linear(rgb).tolist(), 1.]
        raw = modelimport._with_document(raw, doc)
    model = modeldata.load(raw)
    mats, recipes = modelmesh.materials(model, style, {"ksAmbient":.4, "ksDiffuse":.65})
    pieces = modelmesh.geometry(model, {"anchor":[0.,0.,0.], "metres_per_unit":1.})
    board = next(m for m in model.materials if m["name"] == "board")
    factor = board["pbrMetallicRoughness"].get("baseColorFactor", [1., 1., 1., 1.])
    dark_ink = np.dot(factor[:3], [.2126, .7152, .0722]) > .36
    packed = []
    for source, mat in zip(model.materials, mats):
        tex = mat.maps[0][2]
        mat_name = PREFIX + kind + "_" + style + "_" + source["name"]
        if colour and source["name"] == "board":
            mat_name += "_" + colour
        packed.append((replace(mat, name=mat_name), modelmesh.dds(model, recipes[tex])))
    return pieces, packed, dark_ink


@lru_cache(maxsize=1)
def _font():
    return ImageFont.truetype(str(housewindows.ASSETS / "fonts/LiberationSans-Bold.ttf"), 64)


def _lines(style, text):
    """Stack hotel letters and balance long inn names across a short two-sided hanging board. Pure."""
    if style == "blade_hotel":
        return list(text.replace(" ", ""))
    words = text.split()
    if style == "blade_inn" and len(words) > 1:
        choices = [[text], *[[" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))]]
        width, height, *_ = assets.LETTER_AREAS[style]
        font = _font()
        return min(choices, key=lambda lines: max(max(font.getlength(s) for s in lines) / width,
                                                  len(lines) * font.size / height))
    return [text]


def _label(style, text, dark_ink):
    """A small alpha-tested inscription fitted to the printable proportions of its model. Pure."""
    width, height, *_ = assets.LETTER_AREAS[style]
    aspect = width / height
    # Allocate pixels along the long axis; DDS mipmaps also need a power-of-two short side.
    size = ((512, 2 ** round(np.log2(512 / aspect))) if aspect >= 1 else (2 ** round(np.log2(512 * aspect)), 512))
    colour = (31, 32, 29) if dark_ink else (250, 241, 211)
    image = Image.new("RGBA", size, (*colour, 0))
    if text.strip():
        lines = _lines(style, text)
        # Fit to the physical aspect, then sample into the power-of-two DDS.
        font = _font()
        draw = ImageDraw.Draw(image)
        metrics = [draw.textbbox((0, 0), s, font=font) for s in lines]
        w = max(r-l for l, _, r, _ in metrics)
        line_h = max(b-t for _, t, _, b in metrics)
        if w and line_h:
            gap = 6
            mask = Image.new("L", (w, len(lines) * (line_h + gap) - gap))
            ink = ImageDraw.Draw(mask)
            for i, (line, (l, t, r, b)) in enumerate(zip(lines, metrics)):
                ink.text(((w - r - l)/2, i*(line_h+gap) - t), line, font=font, fill=255)
            scale = min(width / mask.width, height / mask.height)
            res = (max(1, round(mask.width * scale / width * size[0])),
                   max(1, round(mask.height * scale / height * size[1])))
            mask = mask.resize(res, Image.Resampling.LANCZOS)
            alpha = image.getchannel("A")
            alpha.paste(mask, ((size[0]-res[0])//2, (size[1]-res[1])//2))
            image.putalpha(alpha)
    return textures.dds_colour(np.asarray(image), "MASK")


def _quad(style, reverse):
    """Local sign lettering face with U increasing to a reader's right and V down. Pure."""
    w, h, cy, cz, side = assets.LETTER_AREAS[style]
    normal = np.array([1.,0.,0.]) if side else np.array([0.,0.,1.])
    if reverse:
        normal = -normal
    centre = np.array([-side if reverse else side, cy, cz])
    right = np.cross(UP, normal)
    uv = np.array([(0,1), (1,1), (1,0), (0,0)])
    v = np.zeros(4, kn5.VERTEX)
    v["pos"] = centre + (uv[:, :1]-.5)*right*w + (.5-uv[:, 1:])*UP*h
    v["normal"], v["tangent"], v["uv"] = normal, right, uv
    return v, np.array([(0,1,2), (0,2,3)], dtype="<u2")


def _material(scan, mat, raw):
    slot = housefacades._slot(scan, mat.name)
    if slot is None:
        housefacades._texture(scan, mat.maps[0][2], lambda: raw)
        slot = len(scan["materials"])
        scan["materials"].append(mat)
    return slot


def _geometry(scan, kind, style, colour, text):
    pieces, packed, dark_ink = _body(kind, style, colour)
    slots = [_material(scan, mat, raw) for mat, raw in packed]
    for part in pieces:
        yield slots[part["material"]], part["vertices"], part["faces"]
    key = hashlib.sha256(f"{style}|{int(dark_ink)}|{text}".encode()).hexdigest()[:24]
    tex = "m2l_board_text_" + key + ".dds"
    housefacades._texture(scan, tex, lambda: _label(style, text, dark_ink))
    for reverse in ((False, True) if kind == "bladeSign" else (False,)):
        # Distinguish the two readable sides when recovering a mounted sign from its print quad.
        name = PREFIX + kind + ("_reverse_" if reverse else "_ink_") + key
        props = [housefacades._scalar(k, x) for k,x in (("ksAlphaRef", .5), ("ksAmbient", .4), ("ksDiffuse", .65))]
        mat = kn5.Material(name, "ksPerPixelAT", 0, 1, 0, props, [("txDiffuse", 0, tex)])
        slot = _material(scan, mat, None)
        yield slot, *_quad(style, reverse)


def apply(scan, rewritten, pieces, mounts, edit, details, append):
    """Replace only the selected sign and lettering, retaining sibling signs and storefronts."""
    for kind, site in mounts.items():
        if not any(field in edit for field in (kind, kind+"Colour", kind+"Text")):
            continue
        style = edit.get(kind) or site.style
        if not style:
            continue
        colour = edit.get(kind + "Colour", site.colour)
        text = edit.get(kind + "Text", _default_text(kind, mounts, edit))
        spans = rewritten[site.owner]
        spans[:] = [span for span in spans if span not in site.spans]
        scan["wall_hidden"].extend(site.spans)
        info = next(scan["meshes"][s[0]] for k,s,_,_ in pieces if k == site.owner and scan["meshes"][s[0]]["renderable"])
        info = {**info, "name":"nocol_bld_sign"}
        for slot, verts, tri in _geometry(scan, kind, style, colour, text):
            v = verts.copy()
            v["pos"] = v["pos"] @ site.pose[:3] + site.pose[3]
            for key in ("normal", "tangent"):
                v[key] = modelmesh._unit(v[key] @ site.pose[:3])
            append(scan, spans, info, slot, v, tri)
        state = {"style": style, "colour": colour, "text": text}
        details["buildingSigns"] = {**details.get("buildingSigns", {}), kind: state}
