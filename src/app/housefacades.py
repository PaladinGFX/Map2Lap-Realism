"""Shared two-metre facade tiles and separate original painted openings on retained house walls."""
from dataclasses import replace
from functools import lru_cache
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from scenery import facades
from track import kn5, textures

STYLES = {"lime_plaster": "Fine lime plaster", "rough_plaster": "Roughcast plaster",
          "larch_vertical": "Vertical larch boards", "timber_horizontal": "Horizontal timber siding",
          "rubble_stone": "Rubble stone", "brickwork": "Facing brick"}
FOLDER = Path(__file__).resolve().parents[2] / "assets" / "house-facades"
TILE_METRES = 2.


def _scalar(name, value):
    return name, float(value), (0., 0.), (0., 0., 0.), (0., 0., 0., 0.)


def _source(slot, scan):
    return next((int(p[1]) for p in scan["materials"][slot].props if p[0] == "m2lFacadeSource"), slot)


def is_openings(mat):
    return "_openings_" in mat.name


def is_relocated(mat):
    return "_rowglass_" in mat.name


def is_base(mat):
    return mat.name.startswith("stu_tile_")


def is_timber_infill(mat):
    """Whether this retained finish needs position-dependent half-timbering over its plaster. Pure."""
    return mat.name.startswith("stu_tile_timber_framing_")


def is_timber_beam(mat):
    """Whether the retained decorative pieces must be replaced when a wall layout changes. Pure."""
    return mat.name == "m2l_half_timber_beams"


def _beam_image():
    """Dark oiled heartwood, sampled inside a vertical board without its joints."""
    with Image.open(FOLDER / "larch_vertical_color.png") as timber:
        grain = np.asarray(timber.crop((4, 0, 27, 1024)).resize((32, 256)).convert("L"), dtype=float)
    grain -= grain.mean()
    colour = np.clip(np.array((81, 64, 51)) + .66 * grain[..., None], 0, 255).astype(np.uint8)
    return textures.dds_mipmaps(Image.fromarray(colour), smallest=1)


def timber_beams(scan):
    """Share one matte wood material on posts, braces and rails throughout an edited track."""
    name = "m2l_half_timber_beams"
    index = _slot(scan, name)
    if index is None:
        image = _texture(scan, name + ".dds", _beam_image)
        props = [_scalar("ksAmbient", .4), _scalar("ksDiffuse", .65), _scalar("ksSpecular", .02)]
        scan["materials"].append(kn5.Material(name, "ksPerPixel", 0, 0, 0, props, [("txDiffuse", 0, image)]))
        index = len(scan["materials"]) - 1
    return index


def _slot(scan, name):
    return next((i for i, mat in enumerate(scan["materials"]) if mat.name == name), None)


def _texture(scan, name, create):
    if not any(t[0] == name for t in scan["textures"]):
        raw = create()
        scan["textures"].append((name, 0, len(raw)))
        scan["wall_images"][name] = raw
    return name


def tile_image(style, role, folder):
    """Read the authored surface tile at track resolution, with Blender +Y tangent normals."""
    with Image.open(folder / f"{style}_{role}.png") as source:
        # A two-metre repeat at 512 px samples the surface about every four millimetres.
        tile = source.resize((512, 512), Image.Resampling.BOX)
    if role == "normal":
        # Averaging the four source directions shortens the vector on rough surfaces.
        directions = np.asarray(tile, dtype=np.float32) / 127.5 - 1
        directions /= np.maximum(np.linalg.norm(directions, axis=2, keepdims=True), 1e-8)
        return Image.fromarray(np.rint((directions + 1) * 127.5).astype(np.uint8))
    return tile


@lru_cache(maxsize=24)
def _dds(style, role, folder=FOLDER):
    """Encode a shared 512 px track tile from the Blender material artwork."""
    tile = tile_image(style, role, folder)
    if role == "normal":
        rgb = np.array(tile)
        rgb[:, :, 1] = 255 - rgb[:, :, 1]  # AC's tangent frame uses cross(T,N), opposite Blender's green.
        return textures.dds_mipmaps(Image.fromarray(rgb), alpha=True, smallest=1, independent=True)
    return textures.dds_mipmaps(tile, smallest=1)


def _chip(rgba):
    stream = io.BytesIO()
    # With zero alpha the shader takes 100% of txDetail. Preserve RGB exactly, even under that alpha.
    Image.new("RGBA", (4, 4), rgba).save(stream, format="DDS")
    return stream.getvalue()


def _surface(scan, slot, style, colour):
    from app import trackhouses
    # Plaster takes a full paint coat. Timber and masonry retain more of their underlying wood or stone tone.
    tile = "lime_plaster" if style == "timber_framing" else style
    strength = 1. if tile.endswith("plaster") else .68 if style in ("larch_vertical", "timber_horizontal") else .5
    palette = np.array(trackhouses.FACADE_COLOURS.get(colour, (1., 1., 1.)))
    rgb = tuple(np.rint(255 * (1 + strength * (palette - 1))).astype(int).tolist())
    # Retain this source's lighting coefficients, and share actual image bytes across source materials and tints.
    original = _source(slot, scan)
    name = f"stu_tile_{style}_{colour}_{original}"
    return tiled_material(scan, slot, name, rgb, FOLDER, "m2l_wall", tile)


def tiled_material(scan, slot, name, rgb, folder, prefix, tile):
    """Reuse a two-metre Blender tile and its normal map across painted roof or wall materials."""
    existing = _slot(scan, name)
    if existing is not None:
        return existing
    chip = _texture(scan, "m2l_wall_paint_" + bytes(rgb).hex() + ".dds", lambda: _chip((*rgb, 0)))
    albedo = _texture(scan, f"{prefix}_{tile}_color.dds", lambda: _dds(tile, "color", folder))
    normal = _texture(scan, f"{prefix}_{tile}_normal.dds", lambda: _dds(tile, "normal", folder))
    maps = _texture(scan, "m2l_wall_matte.dds", lambda: _chip((0, 0, 0, 255)))
    srgb = np.array(rgb) / 255.
    linear = np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)
    original = _source(slot, scan)
    source = scan["materials"][slot]
    props = [p for p in source.props if p[0] in ("ksAmbient", "ksDiffuse", "ksSpecular", "ksSpecularEXP")]
    props += [_scalar("useDetail", 1), _scalar("detailUVMultiplier", 1), _scalar("nmObjectSpace", 0),
              _scalar("isAdditive", 0), _scalar("fresnelMaxLevel", 0), _scalar("m2lFacadeSource", original),
              ("m2lFacadeTint", 0., (0., 0.), tuple(linear.tolist()), (0., 0., 0., 0.))]
    material = replace(source, name=name, shader="ksPerPixelMultiMap", blend=0, alpha_tested=0, props=props,
                       maps=[("txDiffuse", 0, chip), ("txNormal", 1, normal), ("txMaps", 2, maps), ("txDetail", 3, albedo)])
    scan["materials"].append(material)
    return len(scan["materials"]) - 1


def _project(v, tri, origin):
    """Place a square repeat on the wall in metres, with full UVs on horizontal soffits too. Pure."""
    result = v.copy()
    p = v["pos"].astype(float) - np.asarray(origin)
    n = v["normal"].astype(float)
    tangent = np.column_stack((n[:, 2], np.zeros(len(n)), -n[:, 0]))
    length = np.linalg.norm(tangent, axis=1)
    upright = length > 1e-5
    tangent[upright] /= length[upright, None]
    tangent[~upright] = (1, 0, 0)
    down = np.cross(tangent, n)
    result["uv"] = np.column_stack(((p * tangent).sum(1), (p * down).sum(1))) / TILE_METRES
    result["tangent"] = tangent
    return result, tri


def layer(f, scan, slot, kind, edit, v, tri, origin):
    """Select the opaque wall finish for one storey, preserving the original atlas on ordinary walls."""
    from app import trackhouses
    current = scan["materials"][slot]
    style, colour = edit.get("facade"), edit.get("facadeColour") or ""
    if is_base(current):
        if not style and not colour:
            return slot, v, tri
        detail = next((name for role, _, name in current.maps if role == "txDetail"), "")
        if detail and not style:
            style = "timber_framing" if is_timber_infill(current) else detail.removeprefix("m2l_wall_").removesuffix("_color.dds")
        # A previous tiled finish may already be baked into a transferred house. Its material still
        # records the original slot, so replacing it never carries the previous shader's paint chip.
        if detail and style not in STYLES and style != "timber_framing":
            original = _source(slot, scan)
            return trackhouses._material(f, scan, original, "stu", edit), v, tri
    if style in STYLES or style == "timber_framing":
        return _surface(scan, slot, style, colour), *_project(v, tri, origin)
    if kind == "fac":
        # The lighting mask and painted panes live on a separate face with their original atlas coordinates.
        slot = trackhouses._material(f, scan, slot, "fac", {**edit, "windows": "casement"})
        name = f"stu_tile_plain_{slot}"
        existing = _slot(scan, name)
        if existing is None:
            existing = len(scan["materials"])
            scan["materials"].append(replace(scan["materials"][slot], name=name))
        return existing, v, tri
    if style or colour:
        slot = trackhouses._material(f, scan, slot, kind, edit)
    return slot, v, tri


def _apertures(f, scan, original, edit):
    from app import trackhouses
    source = trackhouses._image(f, scan, original).convert("RGB").resize((facades.PX, facades.PX))
    picture = trackhouses.sheet(source, None, edit.get("windows") or "") if edit.get("windows") else source
    mask = Image.new("L", source.size)
    draw = ImageDraw.Draw(mask)
    for x, y, right, bottom, shutters in facades.sheet_windows():
        draw.rectangle((x, y, right, bottom), fill=255)
        draw.rectangle((x - 8, bottom, right + 8, bottom + 12), fill=255)
        if y >= 768:
            draw.rectangle((x - 8, 790, right + 8, 802), fill=255)
        if shutters:
            for left in (x - 28, right + 4):
                r, g, b = source.getpixel((left + 2, y + 4))
                if g > r * 1.25 and g > b * 1.15:
                    draw.rectangle((left, y, left + 24, bottom), fill=255)
    picture.putalpha(mask)
    return textures.dds_colour(np.asarray(picture), "MASK")


def openings(f, scan, slot, edit, hidden=False, relocated=False):
    """Build the original window atlas's cutout or retain its location as an invisible mounting face."""
    original = _source(slot, scan)
    source = scan["materials"][original]
    if source.name.startswith("windowwall_") and "_house_" in source.name:
        index = source.name.split("_")[1]
        level = source.name.rsplit("_", 1)[-1]
        restored = _slot(scan, f"fac_{index}_{level}")
        if restored is not None:
            original, source = restored, scan["materials"][restored]
    level = source.name.rsplit("_", 1)[-1]
    level = level if level in ("0", "1", "2") else "0"
    family = "windowwall" if hidden else "fac"
    role = "rowglass" if relocated else "openings"
    choice = "hidden" if hidden else edit.get("windows") or "original"
    # The generator's night mask matches the fac_ prefix and its final brightness digit.
    name = f"{family}_{original}_{choice}_{role}_{level}"
    existing = _slot(scan, name)
    if existing is not None:
        return existing
    texture = (_texture(scan, "m2l_wall_hidden.dds", lambda: _chip((0, 0, 0, 0))) if hidden else
               _texture(scan, f"m2l_wall_panes_{original}_{choice}.dds", lambda: _apertures(f, scan, original, edit)))
    props = [p for p in source.props if p[0] not in ("m2lFacadeSource", "ksAlphaRef")]
    props += [_scalar("m2lFacadeSource", original), _scalar("ksAlphaRef", .5)]
    scan["materials"].append(replace(source, name=name, shader="ksPerPixelAT", blend=0, alpha_tested=1, props=props,
                                     maps=[("txDiffuse", 0, texture)]))
    return len(scan["materials"]) - 1
