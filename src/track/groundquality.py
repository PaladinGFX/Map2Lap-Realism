"""Native generator ground detail for HD builds, using the same masks and shader as Editor saves."""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

import numpy as np
from PIL import Image

from track import editorinfo, groundmaterial, kn5, textures

DETAILS = ('gc_meadow', 'gc_forest', 'gc_rock')
REPEAT_M = 8.  # The generator's source textures cover 8 m, independent of terrain spacing or country.


def _mask(part):
    """Compose one part's mapped base and ordered overlays into three HD weights and the baked remainder."""
    from app.trackdetail import _coarse_mask, _preview_step
    with zipfile.ZipFile(editorinfo.side_file(part)) as archive:
        data = json.loads(archive.read('tile.json'))
        size = data['size']
        base = editorinfo._image(archive, 'base.png', size)
        weights = {name: np.zeros((size, size), np.float32) for name in DETAILS}
        for index, name in enumerate(data['base']):
            if name in weights:
                weights[name][base == index] = 1.
        for layer in data['layers']:
            alpha = editorinfo._image(archive, layer['mask'], size).astype(np.float32) / 255
            for name, weight in weights.items():
                weight *= 1 - alpha
                if name == layer['material']:
                    weight += alpha
    tile = data['tile']
    raw = _coarse_mask(weights, size, size, tile, _preview_step(size, size))
    return f'ground_{tile[0]}_{tile[1]}', textures.weight_extent(size, size), textures.bc7_weights(raw)


def _details():
    """Encode the generator's deterministic 512 px source images once, shared by every HD tile."""
    from scenery import groundcover
    with tempfile.TemporaryDirectory() as folder:
        paths = groundcover.make_textures(folder)
        result = []
        for name in DETAILS:
            with Image.open(Path(folder) / paths[name]) as image:
                result.append((f'map2lap_hd_{name}.dds', textures.dds_mipmaps(image, bc7=True)))
        return result


def write(path, parts, log=print):
    """Apply HD to a newly converted KN5; preserve every mesh, index, position and baked road pixel."""
    from track import parallel
    scan = kn5.scan(path)
    ground = {m.name for m in scan['materials'] if groundmaterial.is_ground(m.name)}
    if not ground:
        return
    # Only near-ground tiles have paint facts; distant terrain and scenery parts have none.
    sources = [part for part in parts if os.path.isfile(editorinfo.side_file(part))]
    log('HD: adding shared meadow, forest-floor and rock detail layers ...')
    if len(sources) > 1:
        with parallel.pool(parallel.workers(len(sources))) as pool:
            masks = list(pool.map(_mask, sources))
    else:
        masks = [_mask(part) for part in sources]
    by_name = {name: (extent, raw) for name, extent, raw in masks}
    if missing := ground - by_name.keys():
        raise ValueError(f'HD ground is missing tile masks: {sorted(missing)}')
    images = _details()
    materials, extents = list(scan['materials']), {}
    for index, material in enumerate(materials):
        if material.name not in ground:
            continue
        extent, raw = by_name[material.name]
        mask = f'map2lap_hd_{material.name}.dds'
        images.append((mask, raw))
        base = next(name for slot, _, name in material.maps if slot == 'txDiffuse')
        layers = {channel: (images[i][0], None, tuple(256 / REPEAT_M * e for e in extent), False)
                  for i, channel in enumerate('RGB')}
        layers['A'] = (base, None, tuple(groundmaterial.UV_SCALE * e for e in extent), False)
        props = [p for p in material.props if p[0] != 'm2lUVScale']
        props += [('m2lMaskExtent', 1., tuple(extent), (0., 0., 0.), (0., 0., 0., 0.)),
                  ('m2lBaseScale', groundmaterial.UV_SCALE, (0., 0.), (0., 0., 0.), (0., 0., 0., 0.))]
        materials[index] = groundmaterial.classic(replace(material, props=props), groundmaterial.WHITE, mask, layers)
        extents[index] = extent
    vertices = {}
    with open(path, 'rb') as source:
        for i, mesh in enumerate(scan['meshes']):
            if mesh['material'] in extents:
                data = kn5.mesh_arrays(source, mesh)[0]
                data['uv'] /= groundmaterial.UV_SCALE * np.array(extents[mesh['material']])
                vertices[i] = data
    temporary = str(path) + '.hd.tmp'
    try:
        kn5.without_faces(path, temporary, {}, change=kn5.Moved(vertices, {}, {}), materials=materials, textures=images)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


REALISM_ROAD_REPEAT_M = 4.0
REALISM_MICRO_REPEAT_M = 8.0


def _realism_mask(part):
    """Read realism_mask.png from tile archive and pad to globally phase-locked UV_SCALE BC7 mask."""
    with zipfile.ZipFile(editorinfo.side_file(part)) as archive:
        data = json.loads(archive.read('tile.json'))
        tx, ty = data['tile']
        with Image.open(io.BytesIO(archive.read('realism_mask.png'))) as im:
            rgba = np.asarray(im.convert('RGBA'), dtype=np.uint8)
    inner_px = rgba.shape[0]
    mask_px = int(round(inner_px / groundmaterial.UV_SCALE))
    xs, ys = textures.ring_indices(inner_px, inner_px, (tx, ty), (mask_px, mask_px))
    padded = Image.fromarray(rgba[ys[:, None], xs[None, :]], 'RGBA')
    return f'ground_{tx}_{ty}', textures.bc7_weights(textures.dds_weights(padded))


def _realism_details(mode):
    """Generate shared 512 px PBR asphalt, verge, and (hybrid) micro-detail DDS textures + tangent normal maps."""
    from scenery import roadtex
    asphalt, asphalt_n = roadtex.make_pbr_asphalt(roadtex.SURFACE_PX)
    verge, verge_n = roadtex.make_pbr_verge(roadtex.SURFACE_PX)
    deck = roadtex.make_pbr_asphalt_standalone(roadtex.SURFACE_PX)
    out = [
        ('map2lap_sat_asphalt.dds', textures.dds_mipmaps(asphalt, alpha=True, independent=True, bc7=True)),
        ('map2lap_sat_asphalt_n.dds', textures.dds_mipmaps(asphalt_n, alpha=False, bc7=True)),
        ('map2lap_sat_verge.dds', textures.dds_mipmaps(verge, alpha=True, independent=True, bc7=True)),
        ('map2lap_sat_verge_n.dds', textures.dds_mipmaps(verge_n, alpha=False, bc7=True)),
        ('map2lap_sat_asphalt_deck.dds', textures.dds_mipmaps(deck, alpha=False, bc7=True)),
    ]
    if mode == 'hybrid':
        micro, micro_n = roadtex.make_hybrid_micro(roadtex.SURFACE_PX)
        out.extend([
            ('map2lap_sat_micro.dds', textures.dds_mipmaps(micro, alpha=True, independent=True, bc7=True)),
            ('map2lap_sat_micro_n.dds', textures.dds_mipmaps(micro_n, alpha=False, bc7=True)),
        ])
    return out


def write_realism(path, parts, mode='hybrid', log=print):
    """Apply satellite/hybrid PBR road, verge, and micro-detail multilayer shaders to a converted KN5."""
    from track import parallel
    if mode not in ('satellite', 'hybrid'):
        return
    scan = kn5.scan(path)
    ground = {m.name for m in scan['materials'] if groundmaterial.is_ground(m.name)}
    asphalt_idx = [i for i, m in enumerate(scan['materials']) if m.name == 'asphalt']
    if not ground and not asphalt_idx:
        return
    sources = [part for part in parts if os.path.isfile(editorinfo.side_file(part))]
    masks = {}
    if ground and sources:
        log(f'Realism ({mode}): embedding PBR road/verge layers and tile masks ...')
        if len(sources) > 1:
            with parallel.pool(parallel.workers(len(sources))) as pool:
                got = list(pool.map(_realism_mask, sources))
        else:
            got = [_realism_mask(part) for part in sources]
        masks = dict(got)
    existing = {t[0] for t in scan['textures']}
    images = [item for item in _realism_details(mode) if item[0] not in existing]
    for name, raw in groundmaterial.textures():
        if name not in existing:
            images.append((name, raw))
    materials = list(scan['materials'])
    mult_road = (256.0 / REALISM_ROAD_REPEAT_M) / groundmaterial.UV_SCALE
    mult_micro = (256.0 / REALISM_MICRO_REPEAT_M) / groundmaterial.UV_SCALE
    for index, material in enumerate(materials):
        if material.name in ground and material.name in masks:
            mask_name = f'map2lap_sat_{material.name}.dds'
            if mask_name not in existing:
                images.append((mask_name, masks[material.name]))
            base = next(name for slot, _, name in material.maps if slot == 'txDiffuse')
            layers = {
                'R': ('map2lap_sat_asphalt.dds', 'map2lap_sat_asphalt_n.dds', (mult_road, mult_road), True),
                'G': ('map2lap_sat_verge.dds', 'map2lap_sat_verge_n.dds', (mult_road, mult_road), True),
            }
            if mode == 'hybrid':
                layers['B'] = ('map2lap_sat_micro.dds', 'map2lap_sat_micro_n.dds', (mult_micro, mult_micro), True)
            materials[index] = groundmaterial.classic(material, base, mask_name, layers)
        elif material.name == 'asphalt' and not material.blend and not material.alpha_tested:
            materials[index] = groundmaterial.world_colour(material, 'map2lap_sat_asphalt_deck.dds',
                                                           repeat_m=REALISM_ROAD_REPEAT_M)
    temporary = str(path) + '.realism.tmp'
    try:
        kn5.without_faces(path, temporary, {}, materials=materials, textures=images)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
