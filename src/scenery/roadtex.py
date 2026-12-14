"""Comic textures for BeamNG.Earth's road decals, whose game textures we don't have:

- Gravel edge ECA_road_edge_dirt (roads.EDGE_DECAL): a 1.6 m band along the edge of roads without a kerb; u across
  (u = 1 on the asphalt, road edge at roads.EDGE_DECAL_AT), v along (6.4 m per repeat). Opaque from the edge to a
  frayed line, transparent beyond it (alpha test).
- Turn arrows roadmarkings1 (markings.ARROW_CELLS): a 4 x 4 atlas, row 0 left, right, straight, the tip at the front
  (v0 of the cell). Our OBJ -> kn5 chain negates v (obj_to_kn5): whether BeamNG's row 0 ends up at the top or the
  bottom of the image depends on that, so the arrows sit at the top and mirrored in the bottom row.
"""
import math
import random

from PIL import Image, ImageDraw, ImageStat

EDGE_PX = (128, 512)            # across (u), along (v)
EDGE_AT = 0.95                  # (roads.EDGE_DECAL_AT: the asphalt edge)
EDGE_MIN, EDGE_MAX = 0.62, 0.76  # u of the frayed outer line (band 0.3-0.5 m wide)
EDGE_RGB = (166, 154, 128)
ARROW_PX = 512


def verge_colour(image):
    """Tone down pale gravel RGB using its visible mean, preserving its cutout and hue. Pure."""
    alpha = image.getchannel("A") if "A" in image.getbands() else None
    if alpha is not None and not alpha.getbbox():
        return image
    mean = ImageStat.Stat(image.convert("L"), mask=alpha).mean[0]
    # Mid-grey gravel stays distinct from the darker road in headlights. Keep dark soils as authored.
    # Aim just below the limit so DDS quantization cannot shade an already corrected verge twice.
    if mean <= 126:
        return image
    table = [round(v * 123 / mean) for v in range(256)]
    rgb = image.convert("RGB").point(table * 3)
    if alpha is not None:
        rgb.putalpha(alpha)
    return rgb


def make_edge(path, seed=5, scale=1):
    """Draw the same gravel edge at scale times its source resolution (RGBA, seamless along)."""
    if type(scale) is not int or scale not in (1, 4):
        raise ValueError("Edge texture scale must be 1 or 4")
    rng = random.Random(seed)
    w, h = (size * scale for size in EDGE_PX)
    img = Image.new("RGBA", (w, h), EDGE_RGB + (0,))
    px = img.load()
    waves = [(rng.randint(1, 3) * k, rng.uniform(0, 2 * math.pi), rng.uniform(0.4, 1.0) / k) for k in (1, 3, 7, 13)]
    norm = sum(a for _f, _p, a in waves)
    for y in range(h):
        t = 2 * math.pi * y / h
        r = 0.5 + 0.5 * sum(a * math.sin(f * t + p) for f, p, a in waves) / norm
        x0 = int((EDGE_MIN + (EDGE_MAX - EDGE_MIN) * r) * w)
        for x in range(x0, int(EDGE_AT * w) + 1):
            px[x, y] = EDGE_RGB + (255,)
    d = ImageDraw.Draw(img)
    for _ in range(260):            # pebbles: darker and lighter, only in the opaque band
        x, y = rng.uniform(EDGE_MIN * w, EDGE_AT * w), rng.uniform(0, h)
        r = rng.uniform(1.0, 2.6) * scale
        if px[int(x), int(y) % h][3]:
            c = (128, 118, 96) if rng.random() < 0.6 else (198, 188, 162)
            for dy in (-h, 0, h):   # (drawn across the edge: seamless)
                d.ellipse([x - r, y + dy - r, x + r, y + dy + r], fill=c + (255,))
    verge_colour(img).save(path)


def _arrow(d, x0, y0, cell, kind, flip):
    """A white arrow in the cell (x0, y0); tip up (flip: down)."""
    def p(u, v):                    # (u, v) in 0..1 of the cell, v = 0 at the front
        return x0 + u * cell, y0 + ((1 - v) if flip else v) * cell
    c, sw, head, hw = 0.5, 0.07, 0.30, 0.17
    if kind == "through":
        shape = [(c - sw, 0.86), (c - sw, head), (c - hw, head), (c, 0.12), (c + hw, head), (c + sw, head),
                 (c + sw, 0.86)]
        d.polygon([p(u, v) for u, v in shape], fill=(240, 240, 235, 255))
        return
    s = -1 if kind == "left" else 1     # (looking in the driving direction, tip ahead: left is small u)
    stem = [(c - sw, 0.86), (c - sw, 0.40), (c + sw, 0.40), (c + sw, 0.86)]
    arm = [(c - sw * s, 0.40), (c - sw * s, 0.26), (c + 0.12 * s, 0.26), (c + 0.12 * s, 0.40)]
    tip = [(c + 0.12 * s, 0.17), (c + 0.12 * s, 0.49), (c + 0.30 * s, 0.33)]
    for shape in (stem, arm, tip):
        d.polygon([p(u, v) for u, v in shape], fill=(240, 240, 235, 255))


# --- Road surfaces in comic style (a photo in the terrain texture at 12.5 cm per pixel turns a cobblestone into 1-2
# pixels of mush). Drawn coarse enough to stay readable at 12.5 cm per pixel; seamless, 512 px per repeat
# (ground.ROAD_LOOKS: m per repeat).
SURFACE_PX = 512
COBBLE_N = 7                    # stones per repeat and direction (4 m: ~57 cm per stone, ~4.5 pixels in game;
                                # 45 cm were hard to read)
COBBLE_STONES = ((150, 146, 138), (138, 134, 126), (162, 156, 146), (128, 124, 118), (156, 148, 136))
COBBLE_JOINT, COBBLE_JOINT_PX = (84, 80, 74), 9.0


def _cobble(seed):
    """Irregular cobbles without a direction (fit any curve): Voronoi stones on a jittered grid, one colour per stone,
    lighter towards the middle (domed), dark joints; seamless (the grid jitter repeats)."""
    import numpy as np
    n, px = COBBLE_N, SURFACE_PX
    cell = px / n
    rng = np.random.default_rng(seed)
    jx, jy = rng.uniform(0.2, 0.8, (n, n)), rng.uniform(0.2, 0.8, (n, n))
    tint = rng.integers(0, len(COBBLE_STONES), (n, n))
    yy, xx = np.mgrid[0:px, 0:px] + 0.5
    ci, cj = (xx // cell).astype(int), (yy // cell).astype(int)
    d1, d2, own = np.full(xx.shape, np.inf), np.full(xx.shape, np.inf), np.zeros(xx.shape, int)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            i, j = ci + di, cj + dj
            d = np.hypot(xx - (i + jx[j % n, i % n]) * cell, yy - (j + jy[j % n, i % n]) * cell)
            k = (j % n) * n + (i % n)
            closer = d < d1
            d2 = np.where(closer, d1, np.minimum(d2, d))
            own = np.where(closer, k, own)
            d1 = np.where(closer, d, d1)
    col = np.array(COBBLE_STONES, float)[tint.ravel()[own]] * (1.1 - 0.3 * np.clip(d1 / cell, 0, 1))[..., None]
    col[(d2 - d1) < COBBLE_JOINT_PX] = COBBLE_JOINT
    return Image.fromarray(np.uint8(np.clip(col, 0, 255)))


def make_surfaces(tex_dir, seed=31):
    """The comic surfaces as road_<kind>.png into tex_dir (ground.ROAD_LOOKS)."""
    from scenery import groundcover as gc
    looks = {}
    rng = random.Random(seed)
    # Asphalt and concrete in one colour; their blotches are added world-locked (ground.CALM). A first version had
    # blotches and light grains: grains below a pixel turned into noise and the blotches repeated every 4 m, which
    # looked like gravel in game, plus stripes depending on the viewing angle
    looks["road_asphalt"] = gc._base((94, 94, 97))              # (slightly cool: beige under the warm sun otherwise)
    looks["road_concrete"] = gc._base((172, 170, 165))
    img = gc._base((170, 160, 140))                             # gravel: lots of pebbles
    gc._dots(img, rng, [(150, 140, 122), (188, 180, 162), (134, 126, 112), (160, 150, 130)], 900, (6, 14))
    looks["road_gravel"] = img
    img = gc._base((142, 114, 82))                              # dirt: brown, small stones
    gc._dots(img, rng, [(128, 102, 72), (156, 128, 94)], 500, (8, 20))
    gc._dots(img, rng, [(170, 160, 140)], 120, (3, 7))
    looks["road_dirt"] = img
    looks["road_cobble"] = _cobble(seed)
    for name, im in looks.items():
        im.save(f"{tex_dir}/{name}.png")
    return list(looks)


def make_arrows(path):
    """Arrow atlas like roadmarkings1 (RGBA)."""
    img = Image.new("RGBA", (ARROW_PX, ARROW_PX), (240, 240, 235, 0))
    d = ImageDraw.Draw(img)
    cell = ARROW_PX // 4
    for col, kind in enumerate(("left", "right", "through")):
        _arrow(d, col * cell, 0, cell, kind, False)
        _arrow(d, col * cell, 3 * cell, cell, kind, True)
    img.save(path)


def _periodic_octave(px, cells, rng):
    """Smooth 2D periodic value noise (px x px) in [-1, 1] with exact wrap across all edges."""
    import numpy as np
    grid = rng.uniform(-1.0, 1.0, (cells, cells))
    u = np.arange(px, dtype=np.float32) * (cells / px)
    i0 = np.floor(u).astype(np.int64) % cells
    i1 = (i0 + 1) % cells
    f = u - np.floor(u)
    f = f * f * (3.0 - 2.0 * f)
    rows = grid[i0] * (1.0 - f)[:, None] + grid[i1] * f[:, None]
    return rows[:, i0] * (1.0 - f)[None, :] + rows[:, i1] * f[None, :]


def _periodic_fbm(px, octaves, seed):
    """Multi-octave periodic fractal noise normalized near [-1, 1]. Pure."""
    import numpy as np
    rng = np.random.default_rng(seed)
    acc = np.zeros((px, px), dtype=np.float32)
    amp_sum = 0.0
    for cells, weight in octaves:
        c = max(2, min(px, int(cells)))
        acc += _periodic_octave(px, c, rng) * float(weight)
        amp_sum += float(weight)
    return acc / max(1e-6, amp_sum)


def _tangent_normal(height, strength):
    """Convert periodic heightfield (H, W) into a seamless +Z tangent-space RGB normal Image. Pure."""
    import numpy as np
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * float(strength)
    dy = (np.roll(height, 1, axis=0) - np.roll(height, -1, axis=0)) * float(strength)
    nz = np.ones_like(dx)
    inv = 1.0 / np.sqrt(dx * dx + dy * dy + nz * nz)
    rgb = np.stack([
        np.clip(128.0 + (-dx * inv) * 127.0, 0.0, 255.0),
        np.clip(128.0 + (dy * inv) * 127.0, 0.0, 255.0),
        np.clip(128.0 + (nz * inv) * 127.0, 0.0, 255.0),
    ], axis=-1).astype(np.uint8)
    return Image.fromarray(rgb, "RGB")


def make_pbr_asphalt(px=SURFACE_PX, seed=101):
    """Seamless tiled PBR asphalt (RGBA with gloss alpha) and tangent normal map (RGB). Pure."""
    import numpy as np
    rng = np.random.default_rng(seed)
    macro = _periodic_fbm(px, ((8, 0.5), (16, 0.35), (32, 0.25)), seed)
    fine = _periodic_fbm(px, ((max(16, px // 8), 0.55), (max(32, px // 4), 0.45)), seed + 1)
    grain = _periodic_octave(px, max(4, px // 2), rng)
    h = 0.25 * macro + 0.45 * fine + 0.30 * grain
    # Slightly lighter (~103) so multiplying by ground txDiffuse road base (~0.90) yields ~93 asphalt brightness.
    base = np.clip(103.0 + macro * 6.0 + fine * 10.0 + grain * 5.0, 62.0, 148.0)
    rgb = np.stack([base - 1.0, base - 0.5, base + 1.5], axis=-1)
    gloss = np.clip(68.0 + fine * 16.0 - macro * 8.0 + grain * 6.0, 24.0, 118.0)
    rgba = np.dstack([rgb, gloss]).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA"), _tangent_normal(h, 0.45)


def make_pbr_asphalt_standalone(px=SURFACE_PX, seed=101):
    """Seamless standalone RGB asphalt for bridges/decks matching txDiffuse * txDetailR on terrain. Pure."""
    import numpy as np
    rgba, _ = make_pbr_asphalt(px, seed)
    arr = np.asarray(rgba, np.float32)[..., :3] * 0.90
    return Image.fromarray(np.clip(arr + 0.5, 0, 255).astype(np.uint8), "RGB")


def make_pbr_verge(px=SURFACE_PX, seed=202):
    """Seamless tiled PBR roadside gravel/shoulder (RGBA with low gloss alpha) and tangent normal map. Pure."""
    import numpy as np
    rng = np.random.default_rng(seed)
    macro = _periodic_fbm(px, ((8, 0.5), (16, 0.35), (32, 0.25)), seed)
    pebble = _periodic_fbm(px, ((max(16, px // 6), 0.5), (max(32, px // 3), 0.5)), seed + 1)
    speck = _periodic_octave(px, max(4, px // 2), rng)
    h = 0.25 * macro + 0.55 * pebble + 0.20 * speck
    luma = 134.0 + macro * 10.0 + pebble * 18.0 + speck * 6.0
    rgb = np.stack([
        np.clip(luma * 1.04, 70.0, 195.0),
        np.clip(luma * 0.99, 65.0, 188.0),
        np.clip(luma * 0.89, 55.0, 175.0),
    ], axis=-1)
    gloss = np.clip(18.0 + pebble * 5.0, 6.0, 34.0)
    rgba = np.dstack([rgb, gloss]).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA"), _tangent_normal(h, 0.85)


def make_hybrid_micro(px=SURFACE_PX, seed=303):
    """Seamless neutral-mean terrain micro-detail (RGBA with matte gloss) + subtle normal map for Hybrid mode. Pure."""
    import numpy as np
    rng = np.random.default_rng(seed)
    mid = _periodic_fbm(px, ((16, 0.45), (32, 0.35), (64, 0.20)), seed)
    fine = _periodic_fbm(px, ((max(32, px // 4), 0.55), (max(64, px // 2), 0.45)), seed + 1)
    speck = _periodic_octave(px, max(4, px // 2), rng) * 0.4
    h = 0.40 * mid + 0.45 * fine + 0.15 * speck
    # High neutral mean (~238/255) preserves satellite orthophoto hues while adding 8 m surface micro-relief.
    mod = np.clip(238.0 + mid * 10.0 + fine * 11.0 + speck * 4.0, 200.0, 255.0)
    rgb = np.stack([mod * 0.995, mod, mod * 0.985], axis=-1)
    gloss = np.clip(18.0 + fine * 4.0, 8.0, 30.0)
    rgba = np.dstack([rgb, gloss]).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA"), _tangent_normal(h, 0.35)
