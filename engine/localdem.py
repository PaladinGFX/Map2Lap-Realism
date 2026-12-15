"""Local GeoTIFF DEM overlay: multi-raster priority stacking, CRS reprojection, vertical unit conversion, and C2 feathering."""
import hashlib
import json
import math
import os
import struct
import threading

import numpy as np

try:
    import pyproj
    import rasterio
    from rasterio.windows import Window
except ImportError:  # pragma: no cover - pure-Python cog fallback
    pyproj = None
    rasterio = None
    Window = None

import cog

UNITS = ("auto", "meters", "feet", "us_survey_feet")
FEET_TO_M = 0.3048
US_FT_TO_M = 1200.0 / 3937.0
DEFAULT_FEATHER_M = 80.0
MAX_FEATHER_M = 500.0
MAX_EDT_STEPS = 64
MAX_READ_PX = 2048
_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)


def parse_paths(raw):
    """Parse local GeoTIFF path list from JSON array or pathsep-delimited string. Pure."""
    if not raw:
        return ()
    if isinstance(raw, (list, tuple)):
        return tuple(str(p).strip() for p in raw if str(p).strip())
    text = str(raw).strip()
    if not text:
        return ()
    if text.startswith("["):
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("BNE_LOCAL_DEM_PATHS JSON must be a list")
        return tuple(str(p).strip() for p in data if str(p).strip())
    return tuple(p.strip() for p in text.split(os.pathsep) if p.strip())


def fingerprint(paths, feather_m=DEFAULT_FEATHER_M, units="auto"):
    """Deterministic SHA-256 fingerprint of paths, file stats, feather_m, and units for cache invalidation."""
    items = []
    for path in parse_paths(paths):
        resolved = os.path.abspath(os.fspath(path))
        try:
            st = os.stat(resolved)
            items.append((resolved, st.st_size, st.st_mtime_ns))
        except OSError:
            items.append((resolved, -1, -1))
    payload = json.dumps({"files": items, "feather_m": float(feather_m), "units": str(units)}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _smootherstep(t):
    """Quintic C2 smootherstep on t in [0, 1]. Pure."""
    u = np.clip(t, 0.0, 1.0)
    return u * u * u * (u * (6.0 * u - 15.0) + 10.0)


def _unit_scale_from_text(text):
    """Convert unit string to metres multiplier, or None if unrecognized. Pure."""
    if not text:
        return None
    s = str(text).strip().lower().replace("_", " ").replace("-", " ")
    if s in ("m", "metre", "metres", "meter", "meters"):
        return 1.0
    if s in ("us survey foot", "us survey feet", "us ft", "ftus", "foot us", "survey foot"):
        return US_FT_TO_M
    if s in ("ft", "foot", "feet", "international foot", "foot international"):
        return FEET_TO_M
    return None


def _geokey_vertical_unit(path):
    """Read TIFF GeoKey 4099 (VerticalUnitsGeoKey) from a GeoTIFF header if present."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        if len(head) < 16 or head[:2] not in (b"II", b"MM"):
            return None
        bo = "<" if head[:2] == b"II" else ">"
        magic = struct.unpack(bo + "H", head[2:4])[0]
        if magic != 42:
            return None
        ifd_off = struct.unpack(bo + "I", head[4:8])[0]
        if ifd_off + 2 > len(head):
            return None
        n = struct.unpack(bo + "H", head[ifd_off:ifd_off + 2])[0]
        for i in range(n):
            p = ifd_off + 2 + i * 12
            if p + 12 > len(head):
                break
            tag, typ, cnt, val = struct.unpack(bo + "HHII", head[p:p + 12])
            if tag == 34735 and typ == 3 and cnt >= 4 and val + cnt * 2 <= len(head):
                keys = struct.unpack(bo + f"{cnt}H", head[val:val + cnt * 2])
                for k in range(keys[3]):
                    gk, loc, _gcnt, gval = keys[4 + 4 * k:8 + 4 * k]
                    if gk == 4099 and loc == 0:
                        if gval == 9001:
                            return 1.0
                        if gval == 9002:
                            return FEET_TO_M
                        if gval == 9003:
                            return US_FT_TO_M
    except OSError:
        pass
    return None


def _resolve_vertical_scale(path, crs, band_unit, tags, units):
    """Resolve vertical elevation scale factor to metres from explicit units or raster metadata."""
    if units == "meters":
        return 1.0
    if units == "feet":
        return FEET_TO_M
    if units == "us_survey_feet":
        return US_FT_TO_M
    if units != "auto":
        raise ValueError(f"Unsupported local DEM units: {units!r}")
    for candidate in (band_unit, (tags or {}).get("VERTICAL_UNITS"), (tags or {}).get("UNITTYPE")):
        scale = _unit_scale_from_text(candidate)
        if scale is not None:
            return scale
    if crs is not None and pyproj is not None:
        if crs.is_compound:
            for sub in crs.sub_crs_list:
                if sub.is_vertical and sub.axis_info:
                    scale = _unit_scale_from_text(sub.axis_info[0].unit_name)
                    if scale is not None:
                        return scale
                    return float(sub.axis_info[0].unit_conversion_factor or 1.0)
    gk = _geokey_vertical_unit(path)
    if gk is not None:
        return gk
    if crs is not None and pyproj is not None and crs.is_projected and crs.axis_info:
        scale = _unit_scale_from_text(crs.axis_info[0].unit_name)
        if scale is not None:
            return scale
    return 1.0


def _edt_distance_px(valid, max_px):
    """Approximate Euclidean distance (pixels) from False entries in boolean grid `valid`, capped at max_px. Pure."""
    h, w = valid.shape
    dist = np.where(valid, float(max_px + 2), 0.0).astype(np.float32)
    if valid.all() or not valid.any():
        return dist
    d = np.pad(dist, 1, mode="constant", constant_values=0.0)
    s2 = np.float32(math.sqrt(2.0))
    for _ in range(max_px):
        prev = d[1:-1, 1:-1].copy()
        cand = np.minimum(
            np.minimum(d[:-2, 1:-1], d[2:, 1:-1]) + 1.0,
            np.minimum(d[1:-1, :-2], d[1:-1, 2:]) + 1.0,
        )
        diag = np.minimum(
            np.minimum(d[:-2, :-2], d[:-2, 2:]),
            np.minimum(d[2:, :-2], d[2:, 2:]),
        ) + s2
        nxt = np.minimum(prev, np.minimum(cand, diag))
        nxt[~valid] = 0.0
        d[1:-1, 1:-1] = nxt
        if np.array_equal(nxt, prev):
            break
    return d[1:-1, 1:-1]


class _FileRange:
    """Local file range reader for engine/cog.py."""

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self._lock = threading.Lock()

    def read(self, start, end, kind="demand"):
        with self._lock, open(self.path, "rb") as f:
            f.seek(max(0, int(start)))
            return f.read(max(0, int(end) - max(0, int(start))))


def _wgs84_to_utm(lon, lat, zone, north):
    """Pure-NumPy WGS84 geodetic (deg) -> UTM (easting, northing) in metres. Pure."""
    lon0 = (zone - 1) * 6.0 - 180.0 + 3.0
    la, lo, lo0 = np.radians(lat), np.radians(lon), math.radians(lon0)
    ep2 = _WGS84_E2 / (1.0 - _WGS84_E2)
    sin_la, cos_la, tan_la = np.sin(la), np.cos(la), np.tan(la)
    n = _WGS84_A / np.sqrt(1.0 - _WGS84_E2 * sin_la * sin_la)
    t = tan_la * tan_la
    c = ep2 * cos_la * cos_la
    a_ = cos_la * (lo - lo0)
    e2, e4, e6 = _WGS84_E2, _WGS84_E2 ** 2, _WGS84_E2 ** 3
    m = _WGS84_A * (
        (1.0 - e2 / 4.0 - 3.0 * e4 / 64.0 - 5.0 * e6 / 256.0) * la
        - (3.0 * e2 / 8.0 + 3.0 * e4 / 32.0 + 45.0 * e6 / 1024.0) * np.sin(2.0 * la)
        + (15.0 * e4 / 256.0 + 45.0 * e6 / 1024.0) * np.sin(4.0 * la)
        - (35.0 * e6 / 3072.0) * np.sin(6.0 * la)
    )
    easting = 500000.0 + 0.9996 * n * (
        a_ + (1.0 - t + c) * a_ ** 3 / 6.0
        + (5.0 - 18.0 * t + t * t + 72.0 * c - 58.0 * ep2) * a_ ** 5 / 120.0
    )
    northing = 0.9996 * (
        m + n * tan_la * (
            a_ * a_ / 2.0
            + (5.0 - t + 9.0 * c + 4.0 * c * c) * a_ ** 4 / 24.0
            + (61.0 - 58.0 * t + t * t + 600.0 * c - 330.0 * ep2) * a_ ** 6 / 720.0
        )
    )
    if not north:
        northing += 10000000.0
    return easting, northing


def _utm_to_wgs84(x, y, zone, north):
    """Pure-NumPy UTM (easting, northing) -> WGS84 (lon, lat) in degrees. Pure."""
    x = np.asarray(x, np.float64) - 500000.0
    y = np.asarray(y, np.float64) - (0.0 if north else 10000000.0)
    lon0 = (zone - 1) * 6.0 - 180.0 + 3.0
    e2 = _WGS84_E2
    ep2 = e2 / (1.0 - e2)
    e1 = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))
    m = y / 0.9996
    mu = m / (_WGS84_A * (1.0 - e2 / 4.0 - 3.0 * e2 ** 2 / 64.0 - 5.0 * e2 ** 3 / 256.0))
    phi1 = (
        mu + (3.0 * e1 / 2.0 - 27.0 * e1 ** 3 / 32.0) * np.sin(2.0 * mu)
        + (21.0 * e1 ** 2 / 16.0 - 55.0 * e1 ** 4 / 32.0) * np.sin(4.0 * mu)
        + (151.0 * e1 ** 3 / 96.0) * np.sin(6.0 * mu)
    )
    sin_p, cos_p, tan_p = np.sin(phi1), np.cos(phi1), np.tan(phi1)
    n1 = _WGS84_A / np.sqrt(1.0 - e2 * sin_p * sin_p)
    r1 = _WGS84_A * (1.0 - e2) / np.power(1.0 - e2 * sin_p * sin_p, 1.5)
    t1 = tan_p * tan_p
    c1 = ep2 * cos_p * cos_p
    d = x / (n1 * 0.9996)
    lat = phi1 - (n1 * tan_p / r1) * (
        d * d / 2.0
        - (5.0 + 3.0 * t1 + 10.0 * c1 - 4.0 * c1 * c1 - 9.0 * ep2) * d ** 4 / 24.0
        + (61.0 + 90.0 * t1 + 298.0 * c1 + 45.0 * t1 * t1 - 252.0 * ep2 - 3.0 * c1 * c1) * d ** 6 / 720.0
    )
    lon = math.radians(lon0) + (
        d - (1.0 + 2.0 * t1 + c1) * d ** 3 / 6.0
        + (5.0 - 2.0 * c1 + 28.0 * t1 - 3.0 * c1 * c1 + 8.0 * ep2 + 24.0 * t1 * t1) * d ** 5 / 120.0
    ) / cos_p
    return np.degrees(lon), np.degrees(lat)


class _RasterLayer:
    """Thread-safe reader for one local GeoTIFF elevation raster."""

    def __init__(self, path, units):
        self.path = os.path.abspath(os.fspath(path))
        if not os.path.isfile(self.path):
            raise FileNotFoundError(f"Local DEM GeoTIFF not found: {self.path}")
        self._lock = threading.Lock()
        if rasterio is not None and pyproj is not None:
            self._init_rasterio(units)
        else:
            self._init_cog(units)

    def _init_rasterio(self, units):
        self._backend = "rasterio"
        self._ds = rasterio.open(self.path)
        if self._ds.crs is None:
            self._ds.close()
            raise ValueError(f"Local DEM GeoTIFF has no CRS: {self.path}")
        crs = pyproj.CRS.from_user_input(self._ds.crs)
        self.crs_2d = crs.sub_crs_list[0] if crs.is_compound else crs
        self._to_crs = pyproj.Transformer.from_crs("EPSG:4326", self.crs_2d, always_xy=True)
        to_wgs = pyproj.Transformer.from_crs(self.crs_2d, "EPSG:4326", always_xy=True)
        self.width = int(self._ds.width)
        self.height = int(self._ds.height)
        self.nodata = self._ds.nodata
        self._inv = ~self._ds.transform
        # Horizontal linear scale to metres (for feather_m distance transform)
        h_scale = 1.0
        if self.crs_2d.is_projected and self.crs_2d.axis_info:
            h_scale = float(self.crs_2d.axis_info[0].unit_conversion_factor or 1.0)
        xs = np.linspace(self._ds.bounds.left, self._ds.bounds.right, 17)
        ys = np.linspace(self._ds.bounds.bottom, self._ds.bounds.top, 17)
        xx, yy = np.meshgrid(xs, ys)
        lon, lat = to_wgs.transform(xx, yy)
        self.bounds_wgs84 = (float(np.min(lat)), float(np.min(lon)), float(np.max(lat)), float(np.max(lon)))
        if self.crs_2d.is_geographic:
            mid_lat = 0.5 * (self.bounds_wgs84[0] + self.bounds_wgs84[2])
            self.px_m_x = abs(float(self._ds.transform.a)) * 111320.0 * max(0.05, math.cos(math.radians(mid_lat)))
            self.px_m_y = abs(float(self._ds.transform.e)) * 111320.0
        else:
            self.px_m_x = abs(float(self._ds.transform.a)) * h_scale
            self.px_m_y = abs(float(self._ds.transform.e)) * h_scale
        self.px_m = max(1e-3, min(self.px_m_x, self.px_m_y))
        self.scale_m = _resolve_vertical_scale(self.path, crs, self._ds.units[0], self._ds.tags(1), units)

    def _init_cog(self, units):
        self._backend = "cog"
        self._cog = cog.Cog(_FileRange(self.path))
        if self._cog.x0 is None or self._cog.epsg is None:
            raise ValueError(f"Local DEM GeoTIFF lacks CRS/georeferencing: {self.path}")
        self.width = int(self._cog.width)
        self.height = int(self._cog.height)
        self.nodata = self._cog.nodata
        self._epsg = int(self._cog.epsg)
        if self._epsg not in (4326, 3857) and not (32601 <= self._epsg <= 32660 or 32701 <= self._epsg <= 32760):
            raise ValueError(f"Unsupported EPSG {self._epsg} without pyproj/rasterio")
        x0, y1 = float(self._cog.x0), float(self._cog.y0)
        sx, sy = float(self._cog.sx), float(self._cog.sy)
        x1, y0 = x0 + self.width * sx, y1 - self.height * sy
        xs, ys = np.meshgrid(np.linspace(x0, x1, 9), np.linspace(y0, y1, 9))
        lon, lat = self._crs_to_wgs(xs, ys)
        self.bounds_wgs84 = (float(np.min(lat)), float(np.min(lon)), float(np.max(lat)), float(np.max(lon)))
        if self._epsg == 4326:
            mid_lat = 0.5 * (self.bounds_wgs84[0] + self.bounds_wgs84[2])
            self.px_m_x = sx * 111320.0 * max(0.05, math.cos(math.radians(mid_lat)))
            self.px_m_y = sy * 111320.0
        else:
            self.px_m_x, self.px_m_y = sx, sy
        self.px_m = max(1e-3, min(self.px_m_x, self.px_m_y))
        self.scale_m = _resolve_vertical_scale(self.path, None, None, None, units)

    def _wgs_to_crs(self, lon, lat):
        if self._backend == "rasterio":
            return self._to_crs.transform(lon, lat)
        if self._epsg == 4326:
            return lon, lat
        if self._epsg == 3857:
            r = 6378137.0
            x = np.radians(lon) * r
            y = np.log(np.tan(np.pi / 4.0 + np.radians(np.clip(lat, -85.0511, 85.0511)) / 2.0)) * r
            return x, y
        north = self._epsg < 32700
        zone = self._epsg - (32600 if north else 32700)
        return _wgs84_to_utm(lon, lat, zone, north)

    def _crs_to_wgs(self, x, y):
        if self._epsg == 4326:
            return x, y
        if self._epsg == 3857:
            r = 6378137.0
            lon = np.degrees(x / r)
            lat = np.degrees(2.0 * np.arctan(np.exp(y / r)) - np.pi / 2.0)
            return lon, lat
        north = self._epsg < 32700
        zone = self._epsg - (32600 if north else 32700)
        return _utm_to_wgs84(x, y, zone, north)

    def _pixel_coords(self, lon, lat):
        """Fractional pixel-centre (col, row) where pixel (0, 0)'s centre is at (0.0, 0.0)."""
        x, y = self._wgs_to_crs(lon, lat)
        x, y = np.asarray(x, np.float64), np.asarray(y, np.float64)
        if self._backend == "rasterio":
            a, b, c, d, e, f = self._inv[:6]
            col_c = a * x + b * y + c
            row_c = d * x + e * y + f
            return col_c - 0.5, row_c - 0.5
        return (x - self._cog.x0) / self._cog.sx - 0.5, (self._cog.y0 - y) / self._cog.sy - 0.5

    def _read(self, c0, r0, w, h):
        """Read window [r0:r0+h, c0:c0+w] as float64 array with non-valid converted to NaN."""
        with self._lock:
            if self._backend == "rasterio":
                arr = self._ds.read(1, window=Window(c0, r0, w, h)).astype(np.float64)
            else:
                arr = self._cog.read_window(c0, r0, w, h).astype(np.float64)
        if self.nodata is not None:
            if math.isnan(self.nodata):
                arr[~np.isfinite(arr)] = np.nan
            else:
                arr[arr == float(self.nodata)] = np.nan
        arr[~np.isfinite(arr)] = np.nan
        return arr * self.scale_m

    def sample(self, lat, lon, feather_m):
        """Sample (z, weight) for 1D arrays lat, lon using windowed bilinear interpolation and C2 feathering."""
        n = len(lat)
        out_z = np.zeros(n, np.float64)
        out_w = np.zeros(n, np.float64)
        s, w, nn, e = self.bounds_wgs84
        pad_deg = 0.01
        in_box = (lat >= s - pad_deg) & (lat <= nn + pad_deg) & (lon >= w - pad_deg) & (lon <= e + pad_deg)
        if not in_box.any():
            return out_z, out_w
        col, row = self._pixel_coords(lon[in_box], lat[in_box])
        inside = (col >= -0.5) & (col <= self.width - 0.5) & (row >= -0.5) & (row <= self.height - 0.5)
        if not inside.any():
            return out_z, out_w
        idx = np.flatnonzero(in_box)[inside]
        col, row = col[inside], row[inside]
        return self._sample_windowed(col, row, idx, out_z, out_w, feather_m)

    def _sample_windowed(self, col, row, idx, out_z, out_w, feather_m):
        c_clamped = np.clip(col, 0.0, max(0.0, self.width - 1.000001))
        r_clamped = np.clip(row, 0.0, max(0.0, self.height - 1.000001))
        c0 = np.floor(c_clamped).astype(np.int64)
        r0 = np.floor(r_clamped).astype(np.int64)
        c1 = np.minimum(c0 + 1, self.width - 1)
        r1 = np.minimum(r0 + 1, self.height - 1)
        wc0, wr0 = int(c0.min()), int(r0.min())
        wc1, wr1 = int(c1.max()) + 1, int(r1.max()) + 1

        # Split huge sparse spans so memory stays bounded
        if max(wc1 - wc0, wr1 - wr0) > MAX_READ_PX:
            bc = (c0 - wc0) // (MAX_READ_PX // 2)
            br = (r0 - wr0) // (MAX_READ_PX // 2)
            for key in np.unique(np.stack([br, bc], axis=1), axis=0):
                m = (br == key[0]) & (bc == key[1])
                self._sample_windowed(col[m], row[m], idx[m], out_z, out_w, feather_m)
            return out_z, out_w

        # Tight elevation window
        z_win = self._read(wc0, wr0, wc1 - wc0, wr1 - wr0)
        lc0, lc1 = c0 - wc0, c1 - wc0
        lr0, lr1 = r0 - wr0, r1 - wr0
        fu, fv = c_clamped - c0, r_clamped - r0
        a00, a01 = z_win[lr0, lc0], z_win[lr0, lc1]
        a10, a11 = z_win[lr1, lc0], z_win[lr1, lc1]
        valid4 = np.isfinite(a00) & np.isfinite(a01) & np.isfinite(a10) & np.isfinite(a11)
        if not valid4.any():
            return out_z, out_w
        z_val = (a00 * (1.0 - fu) + a01 * fu) * (1.0 - fv) + (a10 * (1.0 - fu) + a11 * fu) * fv

        if feather_m <= 0.0:
            out_z[idx[valid4]] = z_val[valid4]
            out_w[idx[valid4]] = 1.0
            return out_z, out_w

        # Outer rectangle check first (edge distance in metres)
        edge_x = np.minimum(col + 0.5, self.width - 0.5 - col) * self.px_m_x
        edge_y = np.minimum(row + 0.5, self.height - 0.5 - row) * self.px_m_y
        outer_dist = np.minimum(edge_x, edge_y)

        pad_x = int(math.ceil(feather_m / self.px_m_x)) + 2
        pad_y = int(math.ceil(feather_m / self.px_m_y)) + 2
        fc0, fr0 = max(0, wc0 - pad_x), max(0, wr0 - pad_y)
        fc1, fr1 = min(self.width, wc1 + pad_x), min(self.height, wr1 + pad_y)
        # Check if padded region fits comfortably for full-res EDT or needs stride downsampling
        f_win = self._read(fc0, fr0, fc1 - fc0, fr1 - fr0)
        f_valid = np.isfinite(f_win)
        if f_valid.all() and (outer_dist[valid4] >= feather_m).all():
            out_z[idx[valid4]] = z_val[valid4]
            out_w[idx[valid4]] = 1.0
            return out_z, out_w

        # Pad outside actual raster edges with False so outer bounds feather identically to NoData holes
        step = max(1, int(math.ceil(max(feather_m / self.px_m / MAX_EDT_STEPS,
                                        max(fr1 - fr0, fc1 - fc0) / 512.0))))
        if step > 1:
            sh = (fr1 - fr0) // step
            sw = (fc1 - fc0) // step
            sub_valid = f_valid[:sh * step, :sw * step].reshape(sh, step, sw, step).all(axis=(1, 3))
        else:
            sub_valid = f_valid
        # Extend validity grid with 1-px False border wherever window reaches raster edge
        top_edge = fr0 == 0
        bot_edge = fr1 == self.height
        left_edge = fc0 == 0
        right_edge = fc1 == self.width
        padded = np.pad(sub_valid, 1, mode="edge")
        if top_edge:
            padded[0, :] = False
        if bot_edge:
            padded[-1, :] = False
        if left_edge:
            padded[:, 0] = False
        if right_edge:
            padded[:, -1] = False
        max_steps = min(MAX_EDT_STEPS + 2, int(math.ceil(feather_m / (self.px_m * step))) + 2)
        dist_grid = _edt_distance_px(padded, max_steps)[1:-1, 1:-1] * (self.px_m * step)
        # Subtract half a coarse cell when step > 1 so edge transitions stay tight
        sc = np.clip((col - fc0) / step, 0.0, dist_grid.shape[1] - 1.000001)
        sr = np.clip((row - fr0) / step, 0.0, dist_grid.shape[0] - 1.000001)
        sc0, sr0 = np.floor(sc).astype(np.int64), np.floor(sr).astype(np.int64)
        sc1, sr1 = np.minimum(sc0 + 1, dist_grid.shape[1] - 1), np.minimum(sr0 + 1, dist_grid.shape[0] - 1)
        sfu, sfv = sc - sc0, sr - sr0
        d_m = (
            (dist_grid[sr0, sc0] * (1.0 - sfu) + dist_grid[sr0, sc1] * sfu) * (1.0 - sfv)
            + (dist_grid[sr1, sc0] * (1.0 - sfu) + dist_grid[sr1, sc1] * sfu) * sfv
        )
        # Keep exact outer-edge distance cap as well
        d_m = np.minimum(d_m, np.maximum(0.0, outer_dist))
        w_val = _smootherstep(d_m / feather_m)
        ok = valid4 & (w_val > 0.0)
        out_z[idx[ok]] = z_val[ok]
        out_w[idx[ok]] = w_val[ok]
        return out_z, out_w


class LocalDem:
    """Priority-stacked local GeoTIFF DEM reader with C2 boundary feathering into fallback global elevations."""

    def __init__(self, paths, feather_m=DEFAULT_FEATHER_M, units="auto"):
        self.paths = parse_paths(paths)
        self.feather_m = float(feather_m)
        if not math.isfinite(self.feather_m) or not 0.0 <= self.feather_m <= MAX_FEATHER_M:
            raise ValueError(f"feather_m must be between 0 and {MAX_FEATHER_M}")
        if units not in UNITS:
            raise ValueError(f"units must be one of {UNITS}")
        self.units = units
        self.layers = [_RasterLayer(p, units) for p in self.paths]
        if self.layers:
            self.bounds_wgs84 = (
                min(l.bounds_wgs84[0] for l in self.layers),
                min(l.bounds_wgs84[1] for l in self.layers),
                max(l.bounds_wgs84[2] for l in self.layers),
                max(l.bounds_wgs84[3] for l in self.layers),
            )
        else:
            self.bounds_wgs84 = None

    def covers_box(self, s, w, n, e):
        """True if any local raster's WGS84 bounds (plus feather margin) intersect box (s, w, n, e). Pure."""
        if self.bounds_wgs84 is None:
            return False
        bs, bw, bn, be = self.bounds_wgs84
        pad_lat = (self.feather_m + 32.0) / 111320.0
        pad_lon = pad_lat / max(0.05, math.cos(math.radians(max(-80.0, min(80.0, 0.5 * (bs + bn))))))
        return not (n < bs - pad_lat or s > bn + pad_lat or e < bw - pad_lon or w > be + pad_lon)

    def covers_tile(self, z, x, y):
        """True if Web-Mercator tile (z, x, y) overlaps any local DEM raster. Pure."""
        if self.bounds_wgs84 is None:
            return False
        n = float(2 ** z)
        w = x / n * 360.0 - 180.0
        e = (x + 1) / n * 360.0 - 180.0
        lat_n = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / n))))
        lat_s = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (y + 1) / n))))
        return self.covers_box(lat_s, w, lat_n, e)

    def sample(self, lat, lon):
        """Sample stacked local DEM at arbitrary broadcastable lat, lon arrays. Returns (elev_m, blend_weight)."""
        la = np.asarray(lat, dtype=np.float64)
        lo = np.asarray(lon, dtype=np.float64)
        shape = np.broadcast_shapes(la.shape, lo.shape)
        la_f = np.broadcast_to(la, shape).ravel()
        lo_f = np.broadcast_to(lo, shape).ravel()
        z_out = np.zeros(la_f.shape, dtype=np.float64)
        w_out = np.zeros(la_f.shape, dtype=np.float64)
        for layer in reversed(self.layers):
            zl, wl = layer.sample(la_f, lo_f, self.feather_m)
            m = wl > 0.0
            if not m.any():
                continue
            had = w_out > 0.0
            both = m & had
            only = m & ~had
            z_out[both] = z_out[both] * (1.0 - wl[both]) + zl[both] * wl[both]
            z_out[only] = zl[only]
            w_out[m] = 1.0 - (1.0 - w_out[m]) * (1.0 - wl[m])
        if shape == ():
            return float(z_out[0]), float(w_out[0])
        return z_out.reshape(shape), w_out.reshape(shape)

    def blend(self, lat, lon, z_fallback):
        """Overlay priority-stacked local DEM rasters onto z_fallback with C2 boundary feathering."""
        la = np.asarray(lat, dtype=np.float64)
        lo = np.asarray(lon, dtype=np.float64)
        fb = np.asarray(z_fallback, dtype=np.float64)
        shape = np.broadcast_shapes(la.shape, lo.shape, fb.shape)
        z = np.broadcast_to(fb, shape).astype(np.float64, copy=True).ravel()
        la_f = np.broadcast_to(la, shape).ravel()
        lo_f = np.broadcast_to(lo, shape).ravel()
        for layer in reversed(self.layers):
            zl, wl = layer.sample(la_f, lo_f, self.feather_m)
            m = wl > 0.0
            if m.any():
                z[m] = z[m] * (1.0 - wl[m]) + zl[m] * wl[m]
        return float(z[0]) if shape == () else z.reshape(shape)

    def valid_at(self, lat, lon):
        """True where any local raster has valid elevation data at (lat, lon)."""
        if self.bounds_wgs84 is None:
            return False if np.ndim(lat) == 0 else np.zeros(np.shape(lat), dtype=bool)
        _, w = self.sample(lat, lon)
        if np.ndim(lat) == 0 and np.ndim(lon) == 0:
            return bool(w > 0.0)
        return w > 0.0
