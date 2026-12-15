"""TDD tests for satellite imagery fetching, local orthophotos, PBR road/verge textures, ground materials, and farview."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "engine")]

import geodesy  # noqa: E402
import netfetch  # noqa: E402
from scenery import farview, ground, roadtex, satellite  # noqa: E402
from track import editorinfo, groundmaterial, groundquality, kn5, make_obj, make_track_folder, obj_to_kn5  # noqa: E402


def _jpg_bytes(rgb):
    buf = io.BytesIO()
    Image.fromarray(np.asarray(rgb, np.uint8), "RGB").save(buf, "JPEG", quality=92)
    return buf.getvalue()


class SatelliteTransport:
    """Mock HTTP transport for ESRI / EOX / custom tile URLs."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, url, headers, timeout):
        self.calls.append(url)
        return self.handler(url, headers)


class SatelliteFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_netfetch_esri_policy_and_secret_redaction(self):
        f = netfetch.Fetcher()
        p = f.policy("server.arcgisonline.com")
        self.assertTrue(p.allow_prefetch)
        self.assertTrue(p.binary)
        self.assertGreater(p.rate, 0)
        # Redaction removes secret query tokens from error messages and logs
        secret_url = "https://tiles.example.com/18/1/2.png?access_token=MY_SECRET_TOKEN_123&foo=bar"
        redacted = netfetch.redact_url(secret_url)
        self.assertNotIn("MY_SECRET_TOKEN_123", redacted)
        self.assertIn("foo=bar", redacted)

    def test_choose_zoom_auto_and_explicit(self):
        self.assertEqual(satellite.choose_zoom(10, "auto"), 18)
        self.assertEqual(satellite.choose_zoom(60, "auto"), 18)
        self.assertEqual(satellite.choose_zoom(61, "auto"), 17)
        self.assertEqual(satellite.choose_zoom(100, 19), 19)
        self.assertEqual(satellite.choose_zoom(5, "17"), 17)
        with self.assertRaises(ValueError):
            satellite.choose_zoom(10, 15)

    def test_esri_cache_and_429_fallback_to_eox(self):
        esri_tile = np.full((256, 256, 3), (40, 130, 60), np.uint8)
        eox_tile = np.full((256, 256, 3), (80, 90, 140), np.uint8)
        esri_jpg, eox_jpg = _jpg_bytes(esri_tile), _jpg_bytes(eox_tile)
        mode = {"esri_429": False}

        def handler(url, _headers):
            if "arcgisonline.com" in url:
                if mode["esri_429"]:
                    return 429, {"Retry-After": "120"}, b"rate limited"
                return 200, {"content-type": "image/jpeg"}, esri_jpg
            if "eox.at" in url:
                return 200, {"content-type": "image/jpeg"}, eox_jpg
            return 404, {}, b""

        tr = SatelliteTransport(handler)
        fast_pol = {k: netfetch.HostPolicy(rate=1e6, burst=1e6, max_conc=8, allow_prefetch=True, binary=True,
                                           redirect_limited=True, miss_ttl=90 * netfetch.DAY, optional=True)
                    for k in (*netfetch.POLICIES, *netfetch.SATELLITE_POLICIES)}
        fetcher = netfetch.Fetcher(transport=tr, sleep=lambda _: None, policies=fast_pol)
        cache_dir = self.root / "cache" / "satellite"
        frame = geodesy.EnuFrame(47.26, 11.40)

        rgb, used = satellite.render_tile(frame, 0, 0, 128, fetcher=fetcher, cache_dir=str(cache_dir), zoom=18, tone=False)
        self.assertEqual(rgb.shape, (128, 128, 3))
        self.assertIn("esri", used)
        self.assertTrue(any((cache_dir / "esri").rglob("*.jpg")))

        # Second render at same spot uses disk cache with zero network requests
        n_before = len(tr.calls)
        rgb2, _ = satellite.render_tile(frame, 0, 0, 128, fetcher=fetcher, cache_dir=str(cache_dir), zoom=18, tone=False)
        self.assertEqual(len(tr.calls), n_before)
        np.testing.assert_array_equal(rgb, rgb2)

        # Tile (1, 0) under ESRI 429 falls back automatically to EOX
        mode["esri_429"] = True
        rgb3, used3 = satellite.render_tile(frame, 10, 10, 128, fetcher=fetcher, cache_dir=str(cache_dir), zoom=18, tone=False)
        self.assertTrue(any(k.startswith("eox") for k in used3))
        self.assertGreater(float(rgb3[..., 2].mean()), float(rgb3[..., 1].mean()))

    def test_custom_url_template_and_api_key_not_leaked(self):
        custom_tile = np.full((256, 256, 3), (180, 120, 90), np.uint8)
        custom_jpg = _jpg_bytes(custom_tile)
        seen_urls = []

        def handler(url, _headers):
            seen_urls.append(url)
            if "SECRET_KEY_XYZ" not in url:
                return 401, {}, b"unauthorized"
            return 200, {"content-type": "image/jpeg"}, custom_jpg

        tr = SatelliteTransport(handler)
        fetcher = netfetch.Fetcher(transport=tr, sleep=lambda _: None)
        cache_dir = self.root / "cache" / "satellite"
        logs = []
        frame = geodesy.EnuFrame(47.26, 11.40)

        rgb, used = satellite.render_tile(
            frame, 0, 0, 64, fetcher=fetcher, cache_dir=str(cache_dir), zoom=18, tone=False,
            custom_url="https://tiles.example.com/sat/{z}/{x}/{y}.jpg?apikey={apikey}",
            api_key="SECRET_KEY_XYZ", log=logs.append,
        )
        self.assertTrue(any("SECRET_KEY_XYZ" in u for u in seen_urls))
        self.assertTrue(any(k.startswith("custom") for k in used))
        # No secret key in logs or cache directory names
        self.assertFalse(any("SECRET_KEY_XYZ" in str(m) for m in logs))
        for p in cache_dir.rglob("*"):
            self.assertNotIn("SECRET_KEY_XYZ", str(p))

    def test_local_ortho_overrides_and_adjacent_tile_seam_matches(self):
        import pyproj
        import rasterio
        from rasterio.transform import from_origin

        frame = geodesy.EnuFrame(47.26, 11.40)
        # Create a 1 m GeoTIFF orthophoto spanning across tile (0, 0) and tile (1, 0) border x=256 m
        crs = "EPSG:32632"
        to_utm = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        la, lo, _ = frame.enu_to_geodetic(np.array([256.0]), np.array([128.0]), 0.0)
        cx, cy = to_utm.transform(float(lo[0]), float(la[0]))
        x0, y1 = cx - 64.0, cy + 64.0
        img = np.zeros((128, 128, 3), np.uint8)
        # Smooth east-west gradient crossing x=256 m
        img[:, :] = np.linspace(60, 220, 128, dtype=np.uint8)[None, :, None]
        img[..., 1] = 150
        ortho_tif = self.root / "ortho.tif"
        with rasterio.open(ortho_tif, "w", driver="GTiff", height=128, width=128, count=3, dtype="uint8",
                           crs=crs, transform=from_origin(x0, y1, 1.0, 1.0)) as dst:
            dst.write(np.moveaxis(img, 2, 0))

        # Base satellite is flat blue so local ortho stands out clearly
        blue_jpg = _jpg_bytes(np.full((256, 256, 3), (20, 40, 200), np.uint8))
        tr = SatelliteTransport(lambda url, _h: (200, {"content-type": "image/jpeg"}, blue_jpg))
        fetcher = netfetch.Fetcher(transport=tr, sleep=lambda _: None)
        ortho = satellite.LocalOrtho([str(ortho_tif)], feather_m=2.0)

        t0, _ = satellite.render_tile(frame, 0, 0, 256, fetcher=fetcher, cache_dir=str(self.root / "sat"),
                                      zoom=18, ortho=ortho, tone=False)
        t1, _ = satellite.render_tile(frame, 1, 0, 256, fetcher=fetcher, cache_dir=str(self.root / "sat"),
                                      zoom=18, ortho=ortho, tone=False)
        # At row 128 (y=128 m), right edge of tile (0,0) and left edge of tile (1,0) meet continuously
        self.assertGreater(float(t0[128, -1, 1]), 120)
        self.assertLess(abs(float(t0[128, -1, 0]) - float(t1[128, 0, 0])), 5.0)


class RealismGroundShaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_roadtex_pbr_generators_seamless_and_correct_alpha(self):
        asphalt, asphalt_n = roadtex.make_pbr_asphalt(128)
        verge, verge_n = roadtex.make_pbr_verge(128)
        micro, micro_n = roadtex.make_hybrid_micro(128)
        for im, nrm in ((asphalt, asphalt_n), (verge, verge_n), (micro, micro_n)):
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(nrm.mode, "RGB")
            self.assertEqual(im.size, (128, 128))
            a = np.asarray(im)
            # Seamless borders match within 4 levels
            self.assertLess(float(np.abs(a[0].astype(int) - a[-1].astype(int)).mean()), 4.0)
            self.assertLess(float(np.abs(a[:, 0].astype(int) - a[:, -1].astype(int)).mean()), 4.0)
            n = np.asarray(nrm)
            self.assertGreater(float(n[..., 2].mean()), 220.0)  # +Z tangent-space normal
        # Hybrid micro diffuse keeps high neutral mean so satellite colors aren't crushed
        self.assertGreater(float(np.asarray(micro)[..., :3].mean()), 220.0)

    def test_ground_build_and_write_realism_kn5_pipeline(self):
        # Build a minimal tile OBJ + editor zip in hybrid mode and verify KN5 materials/slots/mesh limits
        part = self.root / "t_0_0.obj"
        p = np.array([[0., 0., 0.], [256., 0., 0.], [256., 256., 0.], [0., 256., 0.]])
        uv = ground.phased_uv(np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]]), (0, 0))
        obj = make_obj.Obj(str(part))
        obj.add("1ROAD_ground_0_0", "ground_0_0", p, uv, np.array([[0, 1, 2], [0, 2, 3]]))
        obj.add("1ROAD_deck_0_0", "asphalt", p[:3], p[:3, :2] / 4.0, np.array([[0, 1, 2]]))
        obj.close()
        Image.new("RGB", (64, 64), (110, 125, 90)).save(self.root / "ground_0_0.jpg")
        Image.new("RGB", (64, 64), (92, 92, 94)).save(self.root / "asphalt_ground.jpg")
        part.with_suffix(".mtl").write_text(
            "newmtl ground_0_0\nmap_Kd ground_0_0.jpg\n\nnewmtl asphalt\nmap_Kd asphalt_ground.jpg\n"
        )
        paint = editorinfo.Paint(str(part), 0, 0, 64)
        paint.base(["gc_meadow"], np.zeros((32, 32), np.uint8))
        mask = np.zeros((496, 496, 4), np.uint8)
        mask[:, 200:260, 0] = 255    # R = road
        mask[:, 192:200, 1] = 255    # G = verge shoulder
        mask[:, 260:268, 1] = 255
        mask[:, :192, 2] = 255       # B = hybrid terrain micro-detail
        mask[:, 268:, 2] = 255
        buf = io.BytesIO()
        Image.fromarray(mask, "RGBA").save(buf, "PNG")
        paint.zip.writestr("realism_mask.png", buf.getvalue())
        paint.finish()

        for mode in ("satellite", "hybrid"):
            with self.subTest(mode=mode):
                anchor = self.root / f"{mode}_anchor.json"
                anchor.write_text(json.dumps({"ground_quality": "sd", "ground_mode": mode}))
                out_kn5 = self.root / f"{mode}.kn5"
                obj_to_kn5.convert(str(part), str(out_kn5), str(anchor), parts=[str(part)], log=lambda _: None)
                got = kn5.read(str(out_kn5))
                mats = {m.name: m for m in got["materials"]}
                gm = mats["ground_0_0"]
                self.assertEqual(gm.shader, groundmaterial.NM4)
                self.assertEqual([s for s, _, _ in gm.maps], list(groundmaterial.NM4_SLOTS))
                slots = {s: tex for s, _, tex in gm.maps}
                self.assertEqual(slots["txDiffuse"], "ground_0_0.dds")
                self.assertEqual(slots["txMask"], "map2lap_sat_ground_0_0.dds")
                self.assertIn("asphalt", slots["txDetailR"])
                self.assertIn("verge", slots["txDetailG"])
                if mode == "hybrid":
                    self.assertIn("micro", slots["txDetailB"])
                else:
                    self.assertEqual(slots["txDetailB"], groundmaterial.WHITE)
                self.assertEqual(mats["asphalt"].shader, "ksMultilayer")
                for m in kn5.walk_meshes(got["root"]):
                    self.assertLess(len(m.vertices), 65535)
                self.assertNotIn("KEY=WALL", make_track_folder.SURFACES)

    def test_ground_build_hybrid_paints_road_wear_and_feathered_verge(self):
        import zipfile
        import blockworker
        from scenery import groundcover

        frame = geodesy.EnuFrame(47.26, 11.40)

        def elevation(la, lo, zoom=None):
            return np.full(np.shape(la), 500.0, dtype=np.float64)

        dem = SimpleNamespace(sample=elevation)
        surface = mock.Mock()
        surface.urban = None
        surface.gas_pads = False
        surface.classes.return_value = (np.zeros((129, 129), np.int64), None)
        surface.roads.return_value = ([SimpleNamespace(ids=["r1"], attrs={}, rules={})], None)
        surface.lots.return_value = []
        state = SimpleNamespace(surface=surface, widths=None)
        part = self.root / "t_0_0.obj"
        paint_h = editorinfo.Paint(str(part), 0, 0, 64)
        out_proc = self.root / "proc.jpg"
        out_hyb = self.root / "hyb.jpg"

        # Fake one road segment crossing horizontally across the middle y=128 m
        segs_px = np.array([[0.0, 128.0, 256.0, 128.0]], np.float64)
        fake_road_seg = (segs_px * (ground.TEX_PX / 256.0), np.array([4.0 * (ground.TEX_PX / 256.0)]), np.zeros(1, np.uint8))

        with (
            mock.patch.object(blockworker, "_s", state),
            mock.patch.object(blockworker, "ground", side_effect=lambda f, la, lo, z: z),
            mock.patch.object(groundcover, "materials", return_value=np.full((256, 256), "gc_meadow")),
            mock.patch.object(ground, "_paths", return_value=[]),
            mock.patch.object(ground, "_open_segments", return_value=None),
            mock.patch.object(editorinfo.Paint, "roads", return_value=None),
            mock.patch.object(ground.surfacemod, "paint_roads", side_effect=lambda idx, *a, **kw: idx),
            mock.patch.object(ground.surfacemod, "_road_segments", return_value=fake_road_seg),
            mock.patch.object(ground, "_segment_looks", return_value=np.array([list(ground.ROAD_LOOKS).index("main")], np.uint8)),
            mock.patch.object(ground, "_streams", return_value=None),
            mock.patch.object(ground.leisure, "marks", return_value=None),
        ):
            # Build procedural first (with fake green texture dir)
            gc_dir = self.root / "gc"
            gc_dir.mkdir()
            groundcover.make_textures(str(gc_dir))
            roadtex.make_surfaces(str(gc_dir))
            with mock.patch.dict(os.environ, {"BNE_GROUND_MODE": "procedural"}):
                p_proc, uv_proc, g_proc, _ = ground.build(frame, 1, 0, 0, None, dem, 16, None, None,
                                                          str(gc_dir), str(gc_dir), str(out_proc),
                                                          paint=editorinfo.Paint(str(self.root / "p.obj"), 0, 0, 64))
            # Build hybrid with green-tinted satellite image
            sat_base = np.full((ground.TEX_PX, ground.TEX_PX, 3), (45, 110, 55), np.uint8)
            with (
                mock.patch.dict(os.environ, {"BNE_GROUND_MODE": "hybrid"}),
                mock.patch.object(satellite, "render_tile", return_value=(sat_base, {"esri": 1})),
            ):
                p_hyb, uv_hyb, g_hyb, _ = ground.build(frame, 1, 0, 0, None, dem, 16, None, None,
                                                        str(gc_dir), str(gc_dir), str(out_hyb), paint=paint_h)
            paint_h.finish()

        np.testing.assert_array_equal(p_proc, p_hyb)
        np.testing.assert_array_equal(uv_proc, uv_hyb)
        self.assertEqual(set(g_proc), set(g_hyb))
        # Verify realism_mask.png written and has R=road in middle, G=verge beside road, B=hybrid far from road
        with zipfile.ZipFile(editorinfo.side_file(str(part))) as zf:
            self.assertIn("realism_mask.png", zf.namelist())
            with Image.open(io.BytesIO(zf.read("realism_mask.png"))) as mim:
                marr = np.asarray(mim)
                self.assertEqual(marr.shape[2], 4)
                h = marr.shape[0]
                self.assertGreater(int(marr[h // 2, h // 2, 0]), 200)     # R = road center
                self.assertGreater(int(marr[h // 2 + round(4.5 * h / 256), h // 2, 1]), 50)  # G = shoulder verge
                self.assertGreater(int(marr[10, 10, 2]), 200)           # B = terrain hybrid
        # Road centre in txDiffuse is near-white with macro wear (not raw dark green satellite)
        hyb_img = np.asarray(Image.open(out_hyb))
        self.assertGreater(float(hyb_img[hyb_img.shape[0] // 2, hyb_img.shape[1] // 2].mean()), 200.0)

    def test_farview_uses_satellite_in_hybrid_and_falls_back_when_offline(self):
        frame = geodesy.EnuFrame(47.26, 11.40)
        sat_rgb = np.full((64, 64, 3), (30, 140, 70), np.uint8)
        state = {
            "ground_mode": "hybrid",
            "sat_cache": str(self.root / "sat"),
            "net": netfetch.Fetcher(offline=False),
            "ortho": None,
            "md": mock.Mock(),
            "dem": mock.Mock(),
            "pal": np.asarray(farview.palette(), np.float32),
            "colors": {"gc_meadow": np.array([70., 120., 50.], np.float32)},
            "classes": np.full((256, 3), [70., 120., 50.], np.float32),
            "boxes": farview._boxes({(0, 0)}),
            "core": {(0, 0)},
        }
        out_jpg = self.root / "far_sat.jpg"
        with (
            mock.patch.dict(farview._w, state, clear=True),
            mock.patch.object(farview, "TEX_PX", 64),
            mock.patch.object(satellite, "render_enu", return_value=(sat_rgb, {"esri": 4096})),
        ):
            ok, msgs = farview._texture(47.26, 11.40, 3, 1, 0, True, str(out_jpg))
        self.assertTrue(ok)
        self.assertTrue(out_jpg.is_file())
        loaded = np.asarray(Image.open(out_jpg))
        self.assertGreater(float(loaded[..., 1].mean()), 120.0)

        # Offline / satellite failure falls back cleanly to WorldCover without crashing
        out_fb = self.root / "far_fb.jpg"
        state["md"].rasters.worldcover_box.side_effect = OSError("offline")
        with (
            mock.patch.dict(farview._w, state, clear=True),
            mock.patch.object(farview, "TEX_PX", 16),
            mock.patch.object(farview.heightmap, "surface", return_value=(np.full((65, 65), 400.0), None)),
            mock.patch.object(farview.groundcover, "landuse", return_value=None),
            mock.patch.object(farview.groundcover, "land", return_value=None),
            mock.patch.object(farview.groundcover, "macro", return_value=1.0),
            mock.patch.object(satellite, "render_enu", side_effect=netfetch.Offline("offline")),
        ):
            ok2, msgs2 = farview._texture(47.26, 11.40, 3, 1, 0, True, str(out_fb))
        self.assertTrue(ok2)
        self.assertTrue(out_fb.is_file())


if __name__ == "__main__":
    unittest.main()
