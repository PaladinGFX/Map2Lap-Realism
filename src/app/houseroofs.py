"""Paintable roof finishes with metre-scaled courses on each pitch."""
from pathlib import Path
import re

import numpy as np

from app import housefacades

STYLES = {"clay_tile": "Clay tiles", "wood_shingle": "Wood shingles", "standing_seam": "Standing-seam metal",
          "slate": "Slate", "gravel": "Gravel", "thatch": "Thatch"}
FOLDER = Path(__file__).resolve().parents[2] / "assets" / "house-roofs"


def baked_style(material):
    """Read the selected roof finish from a transferred material's shared detail map. Pure."""
    for role, _, name in material.maps:
        if role == "txDetail" and name.startswith("m2l_roof_"):
            style = name.removeprefix("m2l_roof_").removesuffix("_color.dds")
            return style if style in STYLES else None


def material(scan, slot, style, colour, palette):
    """Build the chosen roof finish with one paint chip and a shared detail/normal pair."""
    source = scan["materials"][slot]
    original = housefacades._source(slot, scan)
    family = scan["materials"][original].name.split("_")[0]
    # A transferred roof keeps its applied paint when only the finish changes.
    paint = next((name for role, _, name in source.maps if role == "txDiffuse"), "")
    chip = re.fullmatch(r"m2l_wall_paint_([0-9a-f]{6})\.dds", paint)
    if not colour and baked_style(source) and chip:
        rgb = tuple(bytes.fromhex(chip[1]))
    else:
        rgb = tuple(np.rint(255 * np.array(palette.get(colour, (1., 1., 1.)))).astype(int))
    name = f"{family}_tile_{style}_{bytes(rgb).hex()}_{original}"
    return housefacades.tiled_material(scan, slot, name, rgb, FOLDER, "m2l_roof", style)


def projected(vertices, triangles, origin, flat_axis):
    """Yield roof triangles with U along the eaves and increasing V towards the gutter. Pure."""
    # A KN5 mesh has 16-bit indices. Separate triangle corners because hips can share a vertex across pitches.
    for start in range(0, len(triangles), 65535 // 3):
        v = vertices[triangles[start:start + 65535 // 3]].copy()
        p = v["pos"].astype(float)
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        n[n[:, 1] < 0] *= -1  # Both windings of a roof panel use the same course direction.
        tangent = np.column_stack((n[:, 2], np.zeros(len(n)), -n[:, 0]))
        length = np.linalg.norm(tangent, axis=1)
        slope = length > 1e-6
        tangent[slope] /= length[slope, None]
        tangent[~slope] = flat_axis
        down = np.cross(tangent, n)
        p -= origin
        v["uv"][:, :, 0] = np.einsum("fvi,fi->fv", p, tangent) / housefacades.TILE_METRES
        v["uv"][:, :, 1] = np.einsum("fvi,fi->fv", p, down) / housefacades.TILE_METRES
        v["tangent"] = tangent[:, None, :]
        yield v.ravel(), np.arange(v.size, dtype="<u2").reshape(-1, 3)
