"""Small shared chimney finishes and upright stacks fitted to the edited roof triangles."""
from functools import lru_cache

import numpy as np
from PIL import Image

from app import housefacades
from track import kn5, obj_to_kn5, textures

STYLES = {"rendered": "Rendered stack", "brick": "Brick twin-flue stack", "steel": "Metal flue"}
PREFIX = "m2l_chimney_"


def seat(triangles, requested, scale):
    """Find a supported base on the highest roof at the chosen AC X/Z and the embed depth for its pitch. Pure."""
    p = np.asarray(triangles, dtype=float)
    if not len(p):
        return None
    xz = p[:, :, [0, 2]]
    edges = xz[:, 1:] - xz[:, :1]
    area = np.abs(np.linalg.det(edges))
    keep = area > 1e-8
    if not keep.any():
        return None
    p, xz, area = p[keep], xz[keep], area[keep]
    inv = np.linalg.inv(edges[keep])
    heights = p[:, :, 1]

    def surface(point):
        weights = np.einsum("ni,nij->nj", point - xz[:, 0], inv)
        inside = (weights.min(1) >= -1e-6) & (weights.sum(1) <= 1 + 1e-6)
        if inside.any():
            return (heights[:, 0] + ((heights[:, 1:] - heights[:, :1]) * weights).sum(1))[inside].max()

    centres = xz.mean(1)
    if requested is None:
        # A large roof triangle generally avoids eaves, hip ends and the centre ridge.
        requested = centres[area.argmax()]
    distance = np.linalg.norm(centres - requested, axis=1)
    # Check the flashing footprint, including its corners, to keep a stack on the roof at an eave click.
    corners = np.array([[-.35, -.35], [-.35, .35], [.35, -.35], [.35, .35]]) * scale
    for point in (requested, *centres[np.argsort(distance)]):
        y = surface(point)
        if y is None:
            continue
        rim = [surface(point + d) for d in corners]
        if all(z is not None for z in rim) and max(rim) - min(rim) <= 1.4 * scale:
            return float(point[0]), float(y), float(point[1]), min(y, *rim) - .04 * scale
    return None


@lru_cache(maxsize=6)
def _image(role):
    source = {"plaster": "lime_plaster", "brick": "brickwork"}.get(role)
    if source:
        with Image.open(housefacades.FOLDER / (source + "_color.png")) as img:
            img = img.convert("RGB").resize((256, 256), Image.Resampling.LANCZOS)
    else:
        rgb = {"metal": (108, 116, 117), "cap": (75, 70, 65), "clay": (150, 86, 59), "flue": (42, 40, 38)}[role]
        img = Image.new("RGB", (4, 4), rgb)
    return textures.dds_mipmaps(img, smallest=1)


def material(scan, role):
    name = PREFIX + role
    index = housefacades._slot(scan, name)
    if index is None:
        tex = housefacades._texture(scan, name + ".dds", lambda: _image(role))
        props = [housefacades._scalar(k, x) for k, x in (("ksAmbient", .4), ("ksDiffuse", .65),
                 ("ksSpecular", .28 if role == "metal" else .025), ("ksSpecularEXP", 18.))]
        index = len(scan["materials"])
        scan["materials"].append(kn5.Material(name, "ksPerPixel", 0, 0, 0, props, [("txDiffuse", 0, tex)]))
    return index


def geometry(style, position, scale):
    """Build textured shaft, cap and flue sections of the selected style at the fitted base. Pure."""
    x, y, z, embedded = position
    base = (embedded - y) / scale
    by_role = {}

    def drum(role, sides, radius, bottom, top, upper=None, offset=0.):
        # Four vertices form a square masonry section; circular flues use eight or twelve sides.
        angles = (np.arange(sides) + (.5 if sides == 4 else 0)) * (2 * np.pi / sides)
        circle = np.column_stack((np.cos(angles), np.sin(angles)))
        low, high = circle * radius, circle * (radius if upper is None else upper)
        pos, uv, faces = by_role.setdefault(role, ([], [], []))
        def point(pair, level):
            return (x + (pair[0] + offset) * scale, y + level * scale, z + pair[1] * scale)
        for k in range(sides):
            j = (k + 1) % sides
            start = len(pos)
            pos.extend((point(low[k], bottom), point(high[k], top), point(high[j], top), point(low[j], bottom)))
            width = np.linalg.norm(low[k] - low[j])
            uv.extend(((0, 0), (0, (top-bottom)/2), (width/2, (top-bottom)/2), (width/2, 0)))
            faces.extend(((start, start+1, start+2), (start, start+2, start+3)))
        start = len(pos)
        pos.extend(point(a, top) for a in high)
        uv.extend(high.tolist())
        faces.extend((start, start+k+1, start+k) for k in range(1, sides-1))

    if style == "steel":
        drum("metal", 12, .22, base, .12, .14)
        drum("metal", 12, .105, .12, 1.37)
        drum("flue", 8, .075, 1.37, 1.46)
        drum("metal", 12, .17, 1.46, 1.53, .055)
    else:
        brick = style == "brick"
        drum("brick" if brick else "plaster", 4, .45 if brick else .37, base, 1.1)
        drum("cap", 4, .5 if brick else .42, 1.1, 1.2)
        for centre in ((-.145, .145) if brick else (0.,)):
            drum("clay", 8, .115, 1.2, 1.42, offset=centre)
            drum("flue", 8, .087, 1.42, 1.425, offset=centre)
    parts = []
    for role, (p, uv, tri) in by_role.items():
        node = obj_to_kn5.mesh_nodes("chimney", 0, False, np.array(p), np.array(uv), np.array(tri))[0]
        parts.append((role, node.vertices, node.indices.reshape(-1, 3)))
    return parts
