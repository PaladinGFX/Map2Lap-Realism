"""TDD tests for engine/localdem.py and its integration in engine/dem.py."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pyproj
import rasterio
from rasterio.transform import from_origin

ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ENGINE / "tests"))

import dem as demmod  # noqa: E402
import localdem  # noqa: E402
import netfetch  # noqa: E402
import revisit  # noqa: E402


def _write_geotiff(path, data, crs, transform, nodata=-9999.0, units=None):
    """Write a single-band float32 GeoTIFF fixture with optional GDAL band units."""
    data = np.asarray(data, dtype=np.float32)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=data.shape[0],
        width=data.shape[1],
        count=1,
        dtype="float32",
        crs=crs,
        transform=transform,
        nodata=nodata,
    ) as dst:
        dst.write(data, 1)
        if units is not None:
            dst.set_band_unit(1, units)


class LocalDemReprojectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_utm_bilinear_subcentimeter_accuracy(self):
        # UTM 32N near Innsbruck: z(x, y) = 500 + 0.04 * (x - x0) - 0.02 * (y - y0)
        crs = "EPSG:32632"
        x0, y1, px = 680000.0, 5240000.0, 2.0
        w, h = 128, 128
        cols = np.arange(w, dtype=np.float64) + 0.5
        rows = np.arange(h, dtype=np.float64) + 0.5
        xx, yy = np.meshgrid(x0 + cols * px, y1 - rows * px)
        z = (500.0 + 0.04 * (xx - x0) - 0.02 * (yy - y1)).astype(np.float32)
        tif = self.root / "utm32n.tif"
        _write_geotiff(tif, z, crs, from_origin(x0, y1, px, px))

        ld = localdem.LocalDem([str(tif)], feather_m=40.0)
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        qx = np.linspace(x0 + 80.0, x0 + 180.0, 25)
        qy = np.linspace(y1 - 180.0, y1 - 80.0, 25)
        qxx, qyy = np.meshgrid(qx, qy)
        lon, lat = to_wgs.transform(qxx, qyy)
        got, weight = ld.sample(lat, lon)
        expected = 500.0 + 0.04 * (qxx - x0) - 0.02 * (qyy - y1)
        np.testing.assert_allclose(weight, 1.0, atol=1e-6)
        np.testing.assert_allclose(got, expected, atol=0.01)

    def test_gda2020_mga55_southern_hemisphere(self):
        # Melbourne area in GDA2020 / MGA Zone 55 (EPSG:7855)
        crs = "EPSG:7855"
        x0, y1, px = 320000.0, 5810000.0, 1.0
        w, h = 128, 128
        cols = np.arange(w, dtype=np.float64) + 0.5
        rows = np.arange(h, dtype=np.float64) + 0.5
        xx, yy = np.meshgrid(x0 + cols * px, y1 - rows * px)
        z = (42.0 + 0.03 * (xx - x0) + 0.015 * (yy - y1)).astype(np.float32)
        tif = self.root / "mga55.tif"
        _write_geotiff(tif, z, crs, from_origin(x0, y1, px, px))

        ld = localdem.LocalDem([str(tif)], feather_m=20.0)
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        qxx = np.array([[x0 + 50.3, x0 + 75.7]])
        qyy = np.array([[y1 - 50.4, y1 - 75.2]])
        lon, lat = to_wgs.transform(qxx, qyy)
        got, weight = ld.sample(lat, lon)
        expected = 42.0 + 0.03 * (qxx - x0) + 0.015 * (qyy - y1)
        np.testing.assert_allclose(weight, 1.0, atol=1e-6)
        np.testing.assert_allclose(got, expected, atol=0.01)

    def test_state_plane_us_survey_feet_and_unit_overrides(self):
        # California State Plane Zone 5 in US survey feet (EPSG:2229)
        crs = "EPSG:2229"
        x0, y1, px = 6400000.0, 1850000.0, 5.0
        w, h = 80, 80
        raw_ft = np.full((h, w), 1000.0, dtype=np.float32)
        tif = self.root / "ca_sp_ft.tif"
        _write_geotiff(tif, raw_ft, crs, from_origin(x0, y1, px, px))

        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        lon, lat = to_wgs.transform(np.array([x0 + 200.0]), np.array([y1 - 200.0]))

        ld_auto = localdem.LocalDem([str(tif)], feather_m=0.0, units="auto")
        got_auto, w_auto = ld_auto.sample(lat, lon)
        self.assertEqual(float(w_auto[0]), 1.0)
        self.assertAlmostEqual(float(got_auto[0]), 1000.0 * (1200.0 / 3937.0), places=3)

        ld_ft = localdem.LocalDem([str(tif)], feather_m=0.0, units="feet")
        got_ft, _ = ld_ft.sample(lat, lon)
        self.assertAlmostEqual(float(got_ft[0]), 1000.0 * 0.3048, places=3)

        ld_m = localdem.LocalDem([str(tif)], feather_m=0.0, units="meters")
        got_m, _ = ld_m.sample(lat, lon)
        self.assertAlmostEqual(float(got_m[0]), 1000.0, places=3)

        # Compound CRS with vertical NAVD88 meters overrides horizontal US survey feet
        tif_compound = self.root / "ca_sp_m.tif"
        _write_geotiff(tif_compound, raw_ft, "EPSG:2229+5703", from_origin(x0, y1, px, px))
        ld_comp = localdem.LocalDem([str(tif_compound)], feather_m=0.0, units="auto")
        got_comp, _ = ld_comp.sample(lat, lon)
        self.assertAlmostEqual(float(got_comp[0]), 1000.0, places=3)

    def test_wgs84_nodata_holes_and_monotonic_c2_feathering(self):
        # 1 m-ish WGS84 raster with a NoData hole and outer edge feathering
        lat_n, lon_w = 47.0, 11.0
        dlon = 1.0 / 111320.0 / np.cos(np.radians(lat_n)) * 2.0  # ~2 m per pixel
        dlat = 2.0 / 111320.0
        w, h = 200, 200
        z = np.full((h, w), 120.0, dtype=np.float32)
        z[90:110, 90:110] = -9999.0
        tif = self.root / "wgs84_hole.tif"
        _write_geotiff(tif, z, "EPSG:4326", from_origin(lon_w, lat_n, dlon, dlat), nodata=-9999.0)

        ld = localdem.LocalDem([str(tif)], feather_m=60.0)
        # Walk from outside west edge into the interior along the south third (clear of the hole)
        lon_line = lon_w + np.linspace(-20.0, 120.0, 71) * (dlon / 2.0)
        lat_line = np.full_like(lon_line, lat_n - 40.0 * dlat)
        fb = np.full_like(lon_line, 100.0)
        blended = ld.blend(lat_line, lon_line, fb)
        self.assertEqual(float(blended[0]), 100.0)
        self.assertAlmostEqual(float(blended[-1]), 120.0, places=3)
        # Monotonically non-decreasing across the feather ramp
        self.assertTrue(np.all(np.diff(blended) >= -1e-4), blended)
        # Smooth midpoint (no abrupt step > 4 m per 2 m sample over a 60 m C2 ramp)
        self.assertLess(float(np.max(np.abs(np.diff(blended)))), 4.0)

        # Inside the NoData hole: blended equals fallback 100.0
        hole_lat = np.array([lat_n - 100.0 * dlat])
        hole_lon = np.array([lon_w + 100.0 * dlon])
        self.assertAlmostEqual(float(ld.blend(hole_lat, hole_lon, np.array([100.0]))[0]), 100.0, places=3)

    def test_priority_stacking_multiple_rasters(self):
        crs = "EPSG:32632"
        x0, y1, px = 680000.0, 5240000.0, 2.0
        # Low-priority wide raster = 200 m
        low = np.full((128, 128), 200.0, dtype=np.float32)
        low_tif = self.root / "low.tif"
        _write_geotiff(low_tif, low, crs, from_origin(x0, y1, px, px))
        # High-priority inset raster = 250 m with a NoData gap in its center
        high = np.full((64, 64), 250.0, dtype=np.float32)
        high[24:40, 24:40] = -9999.0
        high_tif = self.root / "high.tif"
        _write_geotiff(high_tif, high, crs, from_origin(x0 + 64.0, y1 - 64.0, px, px))

        ld = localdem.LocalDem([str(high_tif), str(low_tif)], feather_m=10.0)
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        # Points: [only low, high interior, high NoData center (falls back to low!), outside all]
        pts_x = np.array([x0 + 25.0, x0 + 90.0, x0 + 128.0, x0 - 50.0])
        pts_y = np.array([y1 - 25.0, y1 - 90.0, y1 - 128.0, y1 + 50.0])
        lon, lat = to_wgs.transform(pts_x, pts_y)
        out = ld.blend(lat, lon, np.full(4, 100.0))
        np.testing.assert_allclose(out, [200.0, 250.0, 200.0, 100.0], atol=0.5)

    def test_cog_fallback_without_rasterio(self):
        # Standard EPSG:32632 raster readable through engine/cog.py when rasterio is absent
        crs = "EPSG:32632"
        x0, y1, px = 680000.0, 5240000.0, 2.0
        z = np.full((64, 64), 312.5, dtype=np.float32)
        tif = self.root / "utm_cog.tif"
        _write_geotiff(tif, z, crs, from_origin(x0, y1, px, px))
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        lon, lat = to_wgs.transform(np.array([x0 + 64.0]), np.array([y1 - 64.0]))

        with mock.patch.object(localdem, "rasterio", None):
            ld = localdem.LocalDem([str(tif)], feather_m=10.0)
            got, weight = ld.sample(lat, lon)
        self.assertAlmostEqual(float(weight[0]), 1.0, places=3)
        self.assertAlmostEqual(float(got[0]), 312.5, places=2)


class DemLocalIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _make_flat_dem(self, cache_dir, height=100.0, local_dem=None):
        import io
        from PIL import Image

        class FlatFetcher:
            def __init__(self):
                self.calls = []

            def get(self, url, *, kind="demand", headers=None):
                if url == demmod.COVERAGE_URL:
                    raise netfetch.HostUnavailable("offline")
                self.calls.append(url)
                v = int(round(height)) + 32768
                a = np.zeros((512, 512, 3), np.uint8)
                a[..., 0], a[..., 1] = v // 256, v % 256
                buf = io.BytesIO()
                Image.fromarray(a).save(buf, "PNG")

                class R:
                    body = buf.getvalue()
                return R()

            def miss_alive(self, path, url):
                return False

            def register_chain(self, name, urls):
                pass

        return demmod.Dem(str(cache_dir), fetch_workers=2, fetcher=FlatFetcher(), local_dem=local_dem)

    def test_dem_sample_preserves_submetre_local_feature_and_bypasses_mirror(self):
        crs = "EPSG:32632"
        x0, y1, px = 680000.0, 5240000.0, 0.5
        w, h = 256, 256
        z = np.full((h, w), 120.0, dtype=np.float32)
        # Sharp 4 m-wide ditch of 1.5 m depth that 30 m global DEM wouldn't see
        z[:, 124:132] = 118.5
        tif = self.root / "lidar_05m.tif"
        _write_geotiff(tif, z, crs, from_origin(x0, y1, px, px))

        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        cx_lon, cy_lat = to_wgs.transform(x0 + 64.0, y1 - 64.0)
        far_lat, far_lon = 46.5, 11.2

        ld = localdem.LocalDem([str(tif)], feather_m=10.0)
        cache_dir = self.root / "dem_cache"
        d = self._make_flat_dem(cache_dir, height=100.0, local_dem=ld)

        # Sample across the ditch
        qx = np.array([x0 + 40.0, x0 + 64.0, x0 + 88.0])
        qy = np.full_like(qx, y1 - 64.0)
        qlon, qlat = to_wgs.transform(qx, qy)
        sampled = d.sample(qlat, qlon, 15)
        np.testing.assert_allclose(sampled, [120.0, 118.5, 120.0], atol=0.1)

        # coarse_at must be False inside valid local DEM coverage
        with mock.patch.object(d, "_coverage", return_value={}):
            self.assertFalse(d.coarse_at(float(cy_lat), float(cx_lon)))
            self.assertTrue(d.coarse_at(far_lat, far_lon))

        # Mirror isolation: tile overlapping local DEM must NOT be written to decoded/ mirror
        tx, ty = demmod._tile_xy(cy_lat, cx_lon, 15)
        d.tiles([(15, tx, ty)])
        self.assertFalse(Path(d._mirror_path((15, tx, ty))).exists())

        # Non-overlapping tile STILL uses the mirror normally
        fx, fy = demmod._tile_xy(far_lat, far_lon, 15)
        d.tiles([(15, fx, fy)])
        self.assertTrue(Path(d._mirror_path((15, fx, fy))).exists())

        # Distant z12 datum bias alignment shifts coarse DEM tile toward local 120 m datum
        z12_x, z12_y = demmod._tile_xy(cy_lat, cx_lon, 12)
        d_bias = self._make_flat_dem(self.root / "dem_bias_cache", height=100.0,
                                     local_dem=localdem.LocalDem([str(tif)], feather_m=0.0))
        # Use a wide 6 km x 6 km local raster so z12 has >= 16 valid samples for _shift_to
        wide_tif = self.root / "wide_datum.tif"
        _write_geotiff(wide_tif, np.full((128, 128), 125.0, np.float32), crs,
                       from_origin(x0 - 3000.0, y1 + 3000.0, 50.0, 50.0))
        d_bias.local_dem = localdem.LocalDem([str(wide_tif)], feather_m=0.0)
        z12_tile = d_bias.tiles([(12, z12_x, z12_y)])[(12, z12_x, z12_y)]
        self.assertGreater(float(z12_tile.max()), 110.0)

    def test_fingerprint_and_revisit_code_key_invalidation(self):
        tif = self.root / "fp.tif"
        _write_geotiff(tif, np.ones((16, 16), np.float32), "EPSG:4326", from_origin(11.0, 47.0, 0.001, 0.001))
        sig1 = localdem.fingerprint([str(tif)], 80.0)
        # Modifying the GeoTIFF changes its fingerprint
        _write_geotiff(tif, np.full((16, 16), 2.0, np.float32), "EPSG:4326", from_origin(11.0, 47.0, 0.001, 0.001))
        sig2 = localdem.fingerprint([str(tif)], 80.0)
        self.assertNotEqual(sig1, sig2)

        old_code = list(revisit._code)
        try:
            revisit._code.clear()
            with mock.patch.dict(os.environ, {"BNE_LOCAL_DEM_SIG": sig1}):
                k1 = revisit.code_key()
            revisit._code.clear()
            with mock.patch.dict(os.environ, {"BNE_LOCAL_DEM_SIG": sig2}):
                k2 = revisit.code_key()
            self.assertNotEqual(k1, k2)
        finally:
            revisit._code[:] = old_code


if __name__ == "__main__":
    unittest.main()
