"""Satellite basemap fetcher (ESRI World Imagery + EOX Sentinel-2 fallback + custom XYZ/WMTS) and local GeoTIFF orthophotos."""
import hashlib
import io
import logging
import math
import os
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image

try:
    import pyproj
    import rasterio
    from rasterio.windows import Window
except ImportError:  # pragma: no cover
    pyproj = None
    rasterio = None
    Window = None

import cog
import imagery
import localdem
import netfetch
import staging
from app import settings
from app.paths import ROOT

log = logging.getLogger("earthd.satellite")

TILE = imagery.TILE             # 256 px Web-Mercator tiles
MAX_LAT = imagery.MAX_LAT
CACHE_SUBDIR = "satellite"
ESRI_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
DEFAULT_ZOOM_SMALL = 18
DEFAULT_ZOOM_LARGE = 17
LARGE_TRACK_TILES = 60
VALID_ZOOMS = (17, 18, 19)
ORTHO_FEATHER_M = 2.0
TONE_LUT = imagery.tone_lut(1.0)


@dataclass(frozen=True)
class TileSource:
    id: str
    name: str
    url: str
    min_zoom: int
    max_zoom: int
    api_key: str = ""
    tms: bool = False


ESRI_SOURCE = TileSource("esri", "esri", ESRI_URL, 0, 19)
EOX2023_SOURCE = TileSource("eox2023", "eox2023", imagery.SOURCES["eox2023"].url, 0, 14)
EOX2016_SOURCE = TileSource("eox2016", "eox2016", imagery.SOURCES["eox2016"].url, 0, 14)


def default_cache_dir():
    """Default disk cache root for satellite tiles."""
    return os.path.join(ROOT, "cache", CACHE_SUBDIR)


def choose_zoom(tile_count, requested="auto"):
    """Select satellite zoom level from track tile count and user preference. Pure."""
    if requested is None or requested == "auto":
        return DEFAULT_ZOOM_SMALL if int(tile_count) <= LARGE_TRACK_TILES else DEFAULT_ZOOM_LARGE
    if isinstance(requested, bool):
        raise ValueError("Satellite zoom must be auto, 17, 18, or 19")
    try:
        z = int(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("Satellite zoom must be auto, 17, 18, or 19") from exc
    if z not in VALID_ZOOMS:
        raise ValueError("Satellite zoom must be auto, 17, 18, or 19")
    return z


def validate_template(url):
    """Validate a custom XYZ/WMTS/Mapbox URL template. Pure."""
    if not isinstance(url, str):
        raise ValueError("Custom satellite URL must be text")
    u = url.strip()
    if not u:
        raise ValueError("Custom satellite URL cannot be empty")
    if not (u.startswith("https://") or u.startswith("http://")):
        raise ValueError("Custom satellite URL must start with https:// or http://")
    if "{z}" not in u or "{x}" not in u or ("{y}" not in u and "{ty}" not in u):
        raise ValueError("Custom satellite URL must include {z}, {x}, and {y} (or {ty})")
    return u


def _custom_source_id(template):
    """Stable directory key derived from the redacted URL template (never contains API keys). Pure."""
    digest = hashlib.sha256(netfetch.redact_url(template).encode("utf-8")).hexdigest()[:10]
    return f"custom_{digest}"


def configured_source(custom_url=None, api_key=None):
    """Resolve optional custom TileSource from explicit args, private env handoff, or local settings.json."""
    url = custom_url
    key = api_key
    if url is None:
        env_url = os.environ.get("M2L_SAT_URL", "").strip()
        if env_url:
            url = env_url
            key = os.environ.get("M2L_SAT_API_KEY", "") if key is None else key
        else:
            s = settings.load()
            if s.get("satellite_provider") == "custom" and s.get("satellite_url"):
                url = s["satellite_url"]
                key = s.get("satellite_api_key") or "" if key is None else key
    if not url:
        return None
    template = validate_template(url)
    return TileSource(
        id=_custom_source_id(template),
        name="custom",
        url=template,
        min_zoom=0,
        max_zoom=19,
        api_key=str(key or ""),
        tms="{ty}" in template and "{y}" not in template,
    )


def _format_url(src, z, x, y):
    ty = (1 << z) - 1 - y
    return (
        src.url
        .replace("{z}", str(z))
        .replace("{x}", str(x))
        .replace("{y}", str(y))
        .replace("{ty}", str(ty))
        .replace("{apikey}", src.api_key)
        .replace("{api_key}", src.api_key)
        .replace("{access_token}", src.api_key)
    )


def _decode_rgb(data):
    """Decode JPEG/PNG/WebP bytes to contiguous (256, 256, 3) uint8 RGB."""
    with Image.open(io.BytesIO(data)) as im:
        if im.mode != "RGB":
            im = im.convert("RGB")
        if im.size != (TILE, TILE):
            im = im.resize((TILE, TILE), Image.Resampling.BILINEAR)
        return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))


def _fetch_tile(fetcher, cache_dir, src, z, x, y, offline=False):
    """Fetch or load from disk one tile (256, 256, 3) uint8 RGB; returns None on 404/miss, raises FetchError on outage."""
    path = os.path.join(cache_dir, src.id, str(z), str(x), f"{y}.jpg")
    miss = os.path.join(cache_dir, src.id, str(z), str(x), f"{y}.404")
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                return _decode_rgb(f.read())
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
    url = _format_url(src, z, x, y)
    if fetcher.miss_alive(miss, url):
        return None
    if offline or fetcher.offline_flag:
        raise netfetch.Offline("offline", netfetch.redact_url(url), netfetch.host_of(url))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        host = netfetch.host_of(url)
        if src.name == "custom" and host not in fetcher.policies and host not in netfetch.SATELLITE_POLICIES:
            fetcher.policies[host] = netfetch.CUSTOM_SATELLITE_POLICY
        resp = fetcher.get(url, kind="demand")
    except netfetch.NotFound:
        open(miss, "wb").close()
        return None
    try:
        rgb = _decode_rgb(resp.body)
    except Exception as exc:
        raise netfetch.BadResponse(f"undecodable tile {src.id}/{z}/{x}/{y}: {exc}",
                                   netfetch.redact_url(url), netfetch.host_of(url)) from None
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        Image.fromarray(rgb, "RGB").save(f, "JPEG", quality=92, subsampling=0)
    staging.replace_cached(tmp, path)
    if os.path.isfile(miss):
        try:
            os.remove(miss)
        except OSError:
            pass
    return rgb


def _warp_bilinear_fallback(tiles, nx, ny, qx, qy, cells, cw, out, filled):
    """Pure-NumPy bilinear fallback for arbitrary output sizes when earthfast.tile_warp grid doesn't divide evenly."""
    px = out.shape[0]
    mos = np.zeros((ny * TILE, nx * TILE, 3), np.uint8)
    valid = np.zeros((ny * TILE, nx * TILE), bool)
    for tx, ty, rgb, _al, hole in tiles:
        mos[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE] = rgb
        valid[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE] = True if hole is None else ~hole
    # Upsample (cells+1)^2 mesh coordinates linearly across pixels
    u = np.linspace(0.0, float(cells), px, endpoint=False) + 0.5 / cw
    ci = np.clip(np.floor(u).astype(np.int64), 0, cells - 1)
    cf = u - ci
    qx_rows = qx[ci] * (1.0 - cf)[:, None] + qx[ci + 1] * cf[:, None]
    fx = qx_rows[:, ci] * (1.0 - cf)[None, :] + qx_rows[:, ci + 1] * cf[None, :]
    qy_rows = qy[ci] * (1.0 - cf)[:, None] + qy[ci + 1] * cf[:, None]
    fy = qy_rows[:, ci] * (1.0 - cf)[None, :] + qy_rows[:, ci + 1] * cf[None, :]
    fx -= 0.5
    fy -= 0.5
    x0 = np.floor(fx).astype(np.int64)
    y0 = np.floor(fy).astype(np.int64)
    fu = (fx - x0)[..., None]
    fv = (fy - y0)[..., None]
    mw, mh = nx * TILE, ny * TILE
    ok = (x0 >= 0) & (x0 + 1 < mw) & (y0 >= 0) & (y0 + 1 < mh)
    if not ok.any():
        return 0, False
    ox, oy = np.clip(x0, 0, mw - 2), np.clip(y0, 0, mh - 2)
    v4 = ok & valid[oy, ox] & valid[oy, ox + 1] & valid[oy + 1, ox] & valid[oy + 1, ox + 1]
    val = (
        mos[oy, ox].astype(np.float32) * (1.0 - fu) * (1.0 - fv)
        + mos[oy, ox + 1].astype(np.float32) * fu * (1.0 - fv)
        + mos[oy + 1, ox].astype(np.float32) * (1.0 - fu) * fv
        + mos[oy + 1, ox + 1].astype(np.float32) * fu * fv
    )
    put = (filled == 0) & v4
    out[put] = np.clip(val[put] + 0.5, 0, 255).astype(np.uint8)
    filled[put] = 1
    return int(put.sum()), bool((filled > 0).all())


class _OrthoLayer:
    """Thread-safe reader for one local RGB/RGBA GeoTIFF orthophoto."""

    def __init__(self, path):
        self.path = os.path.abspath(os.fspath(path))
        if not os.path.isfile(self.path):
            raise FileNotFoundError(f"Local orthophoto GeoTIFF not found: {self.path}")
        self._lock = threading.Lock()
        if rasterio is not None and pyproj is not None:
            self._init_rasterio()
        else:
            self._init_cog()

    def _init_rasterio(self):
        self._backend = "rasterio"
        self._ds = rasterio.open(self.path)
        if self._ds.crs is None:
            self._ds.close()
            raise ValueError(f"Local orthophoto GeoTIFF has no CRS: {self.path}")
        crs = pyproj.CRS.from_user_input(self._ds.crs)
        self.crs_2d = crs.sub_crs_list[0] if crs.is_compound else crs
        self._to_crs = pyproj.Transformer.from_crs("EPSG:4326", self.crs_2d, always_xy=True)
        to_wgs = pyproj.Transformer.from_crs(self.crs_2d, "EPSG:4326", always_xy=True)
        self.width = int(self._ds.width)
        self.height = int(self._ds.height)
        self.bands = int(self._ds.count)
        self.nodata = self._ds.nodata
        self._inv = ~self._ds.transform
        xs = np.linspace(self._ds.bounds.left, self._ds.bounds.right, 17)
        ys = np.linspace(self._ds.bounds.bottom, self._ds.bounds.top, 17)
        xx, yy = np.meshgrid(xs, ys)
        lon, lat = to_wgs.transform(xx, yy)
        self.bounds_wgs84 = (float(np.min(lat)), float(np.min(lon)), float(np.max(lat)), float(np.max(lon)))
        h_scale = 1.0
        if self.crs_2d.is_projected and self.crs_2d.axis_info:
            h_scale = float(self.crs_2d.axis_info[0].unit_conversion_factor or 1.0)
        if self.crs_2d.is_geographic:
            mid = 0.5 * (self.bounds_wgs84[0] + self.bounds_wgs84[2])
            self.px_m_x = abs(float(self._ds.transform.a)) * 111320.0 * max(0.05, math.cos(math.radians(mid)))
            self.px_m_y = abs(float(self._ds.transform.e)) * 111320.0
        else:
            self.px_m_x = abs(float(self._ds.transform.a)) * h_scale
            self.px_m_y = abs(float(self._ds.transform.e)) * h_scale
        self.px_m = max(1e-3, min(self.px_m_x, self.px_m_y))

    def _init_cog(self):
        self._backend = "cog"
        self._cog = cog.Cog(localdem._FileRange(self.path))
        if self._cog.x0 is None or self._cog.epsg is None:
            raise ValueError(f"Local orthophoto lacks CRS/georeferencing: {self.path}")
        self.width = int(self._cog.width)
        self.height = int(self._cog.height)
        self.bands = int(self._cog.bands)
        self.nodata = self._cog.nodata
        self._epsg = int(self._cog.epsg)
        x0, y1, sx, sy = float(self._cog.x0), float(self._cog.y0), float(self._cog.sx), float(self._cog.sy)
        xs, ys = np.meshgrid(np.linspace(x0, x0 + self.width * sx, 9), np.linspace(y1 - self.height * sy, y1, 9))
        if self._epsg == 4326:
            lon, lat = xs, ys
        else:
            north = self._epsg < 32700
            zone = self._epsg - (32600 if north else 32700)
            lon, lat = localdem._utm_to_wgs84(xs, ys, zone, north)
        self.bounds_wgs84 = (float(np.min(lat)), float(np.min(lon)), float(np.max(lat)), float(np.max(lon)))
        self.px_m_x, self.px_m_y = sx, sy
        self.px_m = max(1e-3, min(sx, sy))

    def _pixel_coords(self, lon, lat):
        if self._backend == "rasterio":
            x, y = self._to_crs.transform(lon, lat)
            x, y = np.asarray(x, np.float64), np.asarray(y, np.float64)
            a, b, c, d, e, f = self._inv[:6]
            return (a * x + b * y + c) - 0.5, (d * x + e * y + f) - 0.5
        if self._epsg == 4326:
            x, y = lon, lat
        else:
            north = self._epsg < 32700
            zone = self._epsg - (32600 if north else 32700)
            x, y = localdem._wgs84_to_utm(lon, lat, zone, north)
        return (x - self._cog.x0) / self._cog.sx - 0.5, (self._cog.y0 - y) / self._cog.sy - 0.5

    def _read_rgb_valid(self, c0, r0, w, h):
        with self._lock:
            if self._backend == "rasterio":
                win = Window(c0, r0, w, h)
                arr = self._ds.read(window=win)
                mask = self._ds.read_masks(1, window=win) > 0
            else:
                raw = self._cog.read_window(c0, r0, w, h)
                arr = raw[None] if raw.ndim == 2 else np.moveaxis(raw, 2, 0)
                mask = np.ones((h, w), dtype=bool)
                if self.nodata is not None:
                    mask &= arr[0] != self.nodata
        if arr.shape[0] == 1:
            rgb = np.repeat(arr[0:1], 3, axis=0)
        elif arr.shape[0] >= 4:
            rgb = arr[:3]
            mask &= arr[3] > 0
        else:
            rgb = arr[:3]
        if rgb.dtype != np.uint8:
            rgb = np.clip(rgb.astype(np.float32) * (255.0 / max(1.0, float(rgb.max()))), 0, 255).astype(np.uint8)
        return np.moveaxis(rgb, 0, 2), mask

    def sample(self, lat, lon, feather_m):
        """Sample RGB (H, W, 3) uint8 and C2 blend weight (H, W) float32 on grid (lat, lon)."""
        shape = lat.shape
        out_rgb = np.zeros(shape + (3,), np.uint8)
        out_w = np.zeros(shape, np.float32)
        s, w, nn, e = self.bounds_wgs84
        pad = 0.01
        if lat.max() < s - pad or lat.min() > nn + pad or lon.max() < w - pad or lon.min() > e + pad:
            return out_rgb, out_w
        col, row = self._pixel_coords(lon, lat)
        inside = (col >= -0.5) & (col <= self.width - 0.5) & (row >= -0.5) & (row <= self.height - 0.5)
        if not inside.any():
            return out_rgb, out_w
        c_cl = np.clip(col[inside], 0.0, max(0.0, self.width - 1.000001))
        r_cl = np.clip(row[inside], 0.0, max(0.0, self.height - 1.000001))
        c0 = np.floor(c_cl).astype(np.int64)
        r0 = np.floor(r_cl).astype(np.int64)
        c1 = np.minimum(c0 + 1, self.width - 1)
        r1 = np.minimum(r0 + 1, self.height - 1)
        wc0, wr0 = max(0, int(c0.min()) - 1), max(0, int(r0.min()) - 1)
        wc1, wr1 = min(self.width, int(c1.max()) + 2), min(self.height, int(r1.max()) + 2)
        rgb_win, valid_win = self._read_rgb_valid(wc0, wr0, wc1 - wc0, wr1 - wr0)
        lc0, lc1 = c0 - wc0, c1 - wc0
        lr0, lr1 = r0 - wr0, r1 - wr0
        fu, fv = (c_cl - c0)[:, None], (r_cl - r0)[:, None]
        v4 = valid_win[lr0, lc0] & valid_win[lr0, lc1] & valid_win[lr1, lc0] & valid_win[lr1, lc1]
        if not v4.any():
            return out_rgb, out_w
        val = (
            rgb_win[lr0, lc0].astype(np.float32) * (1.0 - fu) * (1.0 - fv)
            + rgb_win[lr0, lc1].astype(np.float32) * fu * (1.0 - fv)
            + rgb_win[lr1, lc0].astype(np.float32) * (1.0 - fu) * fv
            + rgb_win[lr1, lc1].astype(np.float32) * fu * fv
        )
        edge_x = np.minimum(col[inside] + 0.5, self.width - 0.5 - col[inside]) * self.px_m_x
        edge_y = np.minimum(row[inside] + 0.5, self.height - 0.5 - row[inside]) * self.px_m_y
        dist_m = np.minimum(edge_x, edge_y)
        if feather_m > 0.0 and (not valid_win.all() or (dist_m < feather_m).any()):
            pad_px = max(2, int(math.ceil(feather_m / self.px_m)) + 2)
            fc0, fr0 = max(0, wc0 - pad_px), max(0, wr0 - pad_px)
            fc1, fr1 = min(self.width, wc1 + pad_px), min(self.height, wr1 + pad_px)
            _, f_valid = self._read_rgb_valid(fc0, fr0, fc1 - fc0, fr1 - fr0)
            padded = np.pad(f_valid, 1, mode="edge")
            if fr0 == 0:
                padded[0, :] = False
            if fr1 == self.height:
                padded[-1, :] = False
            if fc0 == 0:
                padded[:, 0] = False
            if fc1 == self.width:
                padded[:, -1] = False
            steps = min(localdem.MAX_EDT_STEPS + 2, int(math.ceil(feather_m / self.px_m)) + 2)
            dgrid = localdem._edt_distance_px(padded, steps)[1:-1, 1:-1] * self.px_m
            dc = np.clip((col[inside] - fc0).astype(np.int64), 0, dgrid.shape[1] - 1)
            dr = np.clip((row[inside] - fr0).astype(np.int64), 0, dgrid.shape[0] - 1)
            dist_m = np.minimum(dist_m, dgrid[dr, dc])
            w_val = localdem._smootherstep(dist_m / feather_m).astype(np.float32)
        else:
            w_val = np.ones(len(c_cl), dtype=np.float32)
        w_val[~v4] = 0.0
        rgb_res = out_rgb[inside]
        w_res = out_w[inside]
        rgb_res[v4] = np.clip(val[v4] + 0.5, 0, 255).astype(np.uint8)
        w_res[v4] = w_val[v4]
        out_rgb[inside] = rgb_res
        out_w[inside] = w_res
        return out_rgb, out_w


class LocalOrtho:
    """Priority-stacked local RGB/RGBA GeoTIFF orthophoto overlay."""

    def __init__(self, paths, feather_m=ORTHO_FEATHER_M):
        self.paths = localdem.parse_paths(paths)
        self.feather_m = float(feather_m)
        self.layers = [_OrthoLayer(p) for p in self.paths]

    def overlay(self, lat, lon, rgb):
        """Overlay priority-stacked local orthophotos onto (H, W, 3) uint8 rgb. Returns (rgb, used_texels)."""
        if not self.layers:
            return rgb, 0
        out = rgb.astype(np.float32, copy=True)
        used = np.zeros(lat.shape, dtype=bool)
        for layer in reversed(self.layers):
            lrgb, lw = layer.sample(lat, lon, self.feather_m)
            m = lw > 0.0
            if m.any():
                w = lw[m][:, None]
                out[m] = out[m] * (1.0 - w) + lrgb[m].astype(np.float32) * w
                used |= m
        return np.clip(out + 0.5, 0, 255).astype(np.uint8), int(used.sum())


def render_enu(frame, x0, y0, size, px, *, fetcher=None, cache_dir=None, zoom="auto", max_zoom=19,
               tile_count=1, ortho=None, tone=True, custom_url=None, api_key=None, offline=False, log=print):
    """Render ENU square [x0, x0+size] x [y0, y0+size] at px x px (row 0 north, col 0 west).

    Fetches ESRI World Imagery (or custom XYZ template) with automatic zoom step-down and EOX Sentinel-2 fallback,
    applies tone_lut when tone=True, and overlays LocalOrtho at top priority. Returns (rgb uint8 [px, px, 3], used dict).
    """
    cache_dir = cache_dir or default_cache_dir()
    fetcher = fetcher if fetcher is not None else netfetch.Fetcher(offline=offline)
    z_req = min(max_zoom, choose_zoom(tile_count, zoom))
    custom = configured_source(custom_url, api_key)
    chain = ([custom] if custom is not None else []) + [ESRI_SOURCE, EOX2023_SOURCE, EOX2016_SOURCE]

    where = imagery.EnuSquare(frame, float(x0), float(y0), float(size))
    cells = min(imagery.MESH_CELLS, px)
    while cells > 1 and px % cells != 0:
        cells //= 2
    cw = px // cells
    lat_raw, lon = where.grid(cells)
    lat = np.clip(lat_raw, -MAX_LAT, MAX_LAT)
    zw = min(z_req, imagery.zoom_for(float(lat[cells // 2, cells // 2]), float(size) / px))

    out = np.zeros((px, px, 3), np.uint8)
    filled = np.zeros((px, px), np.uint8)
    used = {}
    last_err = None

    for src in chain:
        z_start = min(zw, src.max_zoom)
        if z_start < src.min_zoom:
            continue
        for z in range(z_start, max(src.min_zoom - 1, min(z_start, 14) - 1), -1):
            n = 2 ** z
            fx, fy = imagery.mercator_px(lat, lon, z)
            w = TILE * n
            fx = fx - w * np.round((fx - fx[0, 0]) / w)
            tx0, tx1 = int(math.floor(fx.min() - 1)) // TILE, int(math.floor(fx.max() + 1)) // TILE
            ty0 = max(0, int(math.floor(fy.min() - 1)) // TILE)
            ty1 = min(n - 1, int(math.floor(fy.max() + 1)) // TILE)
            nx, ny = tx1 - tx0 + 1, ty1 - ty0 + 1
            if nx * ny > imagery.MAX_MOSAIC or ny <= 0:
                continue
            tiles = []
            failed = False
            for ty in range(ty0, ty1 + 1):
                for tx in range(tx0, tx1 + 1):
                    try:
                        rgb = _fetch_tile(fetcher, cache_dir, src, z, tx % n, ty, offline=offline)
                    except netfetch.FetchError as exc:
                        last_err = exc
                        failed = True
                        break
                    if rgb is not None:
                        tiles.append((tx - tx0, ty - ty0, rgb, 255, None))
                if failed:
                    break
            if failed or not tiles:
                if failed:
                    break
                continue
            qx = np.ascontiguousarray(fx - tx0 * TILE, np.float64)
            qy = np.ascontiguousarray(fy - ty0 * TILE, np.float64)
            try:
                import fast
                fast.require(108, "imagery tile_warp")
                if cells * cw == px:
                    hits, _rh, full, _dec = fast._ef.tile_warp(tiles, nx, ny, qx, qy, cells, cw, out, filled)
                else:
                    hits, full = _warp_bilinear_fallback(tiles, nx, ny, qx, qy, cells, cw, out, filled)
            except Exception:
                hits, full = _warp_bilinear_fallback(tiles, nx, ny, qx, qy, cells, cw, out, filled)
            if hits:
                used[src.name] = used.get(src.name, 0) + int(hits)
            if full:
                break
        if (filled > 0).all():
            break

    if tone and (filled > 0).any():
        m = filled > 0
        out[m] = TONE_LUT[out[m]]

    ortho_hits = 0
    if ortho is not None and ortho.layers:
        sp = float(size) / px
        col_i, row_i = np.meshgrid(np.arange(px), np.arange(px))
        wx = float(x0) + (col_i + 0.5) * sp
        wy = float(y0) + float(size) - (row_i + 0.5) * sp
        la_px, lo_px, _ = frame.enu_to_geodetic(wx, wy, 0.0)
        out, ortho_hits = ortho.overlay(la_px, lo_px, out)
        if ortho_hits:
            used["ortho"] = ortho_hits

    if not (filled > 0).any() and ortho_hits == 0:
        if last_err is not None:
            raise last_err
        raise netfetch.FetchFailed("No satellite imagery tiles available")

    return out, used


def render_tile(frame, tx, ty, tex_px, *, fetcher=None, cache_dir=None, zoom="auto", tile_count=1,
                ortho=None, tone=True, custom_url=None, api_key=None, offline=False, log=print):
    """Render one 256 m tile (tx, ty) in ENU at tex_px x tex_px (row 0 north, col 0 west)."""
    x0, y0 = tx * 256.0, ty * 256.0
    return render_enu(
        frame, x0, y0, 256.0, tex_px,
        fetcher=fetcher, cache_dir=cache_dir, zoom=zoom, tile_count=tile_count,
        ortho=ortho, tone=tone, custom_url=custom_url, api_key=api_key, offline=offline, log=log,
    )
