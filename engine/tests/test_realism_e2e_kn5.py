"""End-to-end offline integration test combining Local GeoTIFF DEM, Custom HTTP Satellite Tiles, Hybrid PBR Multilayer KN5 shaders, and Rust Road/Skirt Smoothing."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from PIL import Image
import pyproj
import rasterio
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "engine"), str(ROOT / "engine" / "tests")]

import blockworker  # noqa: E402
import dem as demmod  # noqa: E402
import fast  # noqa: E402
import geodesy  # noqa: E402
import grading  # noqa: E402
import localdem  # noqa: E402
import netfetch  # noqa: E402
import roads  # noqa: E402
from scenery import ground, groundcover, roadtex, satellite  # noqa: E402
from track import editorinfo, groundmaterial, kn5, make_obj, make_track_folder, obj_to_kn5  # noqa: E402


def _make_jpeg_bytes(rgb):
    buf = io.BytesIO()
    Image.fromarray(np.asarray(rgb, dtype=np.uint8), "RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()


class RealismEndToEndKn5Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_geotiff_dem_satellite_http_hybrid_kn5_and_road_smoothing_e2e(self):
        secret_key = "test-secret-key"
        frame = geodesy.EnuFrame(47.2600, 11.4000)

        # 1. Synthesize a 1 m UTM GeoTIFF DEM spanning tile (0, 0) [0..256] x [0..256] with margin:
        #    - 30 m DEM staircase climbing along east axis x near y = 128 m
        #    - 40-degree hillside north of y = 136 m
        crs = "EPSG:32632"
        to_utm = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        la_c, lo_c, _ = frame.enu_to_geodetic(128.0, 128.0, 0.0)
        cx, cy = to_utm.transform(float(lo_c), float(la_c))
        px_m = 1.0
        w, h = 640, 448
        x0_utm = cx - w * 0.5 * px_m
        y1_utm = cy + h * 0.5 * px_m
        cols = np.arange(w, dtype=np.float64) + 0.5
        rows = np.arange(h, dtype=np.float64) + 0.5
        ux, uy = np.meshgrid(x0_utm + cols * px_m, y1_utm - rows * px_m)
        to_wgs = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        glo, glat = to_wgs.transform(ux.ravel(), uy.ravel())
        ex, ny, _ = frame.geodetic_to_enu(glat, glo, 0.0)
        ex = ex.reshape(h, w)
        ny = ny.reshape(h, w)
        slope40 = np.tan(np.radians(40.0))
        z_dem = (100.0 + 0.08 * 30.0 * np.floor((ex + 120.0) / 30.0) + np.maximum(0.0, ny - 136.0) * slope40).astype(np.float32)
        dem_tif = self.root / "local_lidar_utm.tif"
        with rasterio.open(
            dem_tif,
            "w",
            driver="GTiff",
            height=h,
            width=w,
            count=1,
            dtype="float32",
            crs=crs,
            transform=from_origin(x0_utm, y1_utm, px_m, px_m),
            nodata=-9999.0,
        ) as dst:
            dst.write(z_dem, 1)

        # Offline mock global DEM returning flat 100 m everywhere outside local GeoTIFF
        png_buf = io.BytesIO()
        v = 100 + 32768
        tile_arr = np.zeros((512, 512, 3), dtype=np.uint8)
        tile_arr[..., 0], tile_arr[..., 1] = v // 256, v % 256
        Image.fromarray(tile_arr).save(png_buf, "PNG")
        flat_png = png_buf.getvalue()

        class MockDemFetcher:
            def get(self, url, *, kind="demand", headers=None):
                if url == demmod.COVERAGE_URL:
                    raise netfetch.HostUnavailable("offline")
                return SimpleNamespace(body=flat_png)

            def miss_alive(self, path, url):
                return False

            def register_chain(self, name, urls):
                pass

        ld = localdem.LocalDem([str(dem_tif)], feather_m=80.0)
        dem = demmod.Dem(str(self.root / "dem_cache"), fetch_workers=2, fetcher=MockDemFetcher(), local_dem=ld)

        la_in, lo_in, _ = frame.enu_to_geodetic(128.0, 128.0, 0.0)
        la_far, lo_far, _ = frame.enu_to_geodetic(128.0, 600.0, 0.0)
        with mock.patch.object(dem, "_coverage", return_value={}):
            self.assertFalse(dem.coarse_at(float(la_in), float(lo_in)))
            self.assertTrue(dem.coarse_at(float(la_far), float(lo_far)))

        # Verify smooth C2 boundary feathering from north GeoTIFF edge (y ~ 352 m) toward outer global fallback
        edge_y = np.array([128.0, 290.0, 325.0, 355.0, 420.0])
        ela, elo, _ = frame.enu_to_geodetic(np.full_like(edge_y, 128.0), edge_y, 0.0)
        ez = dem.sample(ela, elo, 15)
        self.assertGreater(float(ez[1]), float(ez[2]))
        self.assertGreater(float(ez[2]), float(ez[3]))
        self.assertAlmostEqual(float(ez[-1]), 100.0, delta=0.1)

        # 2. Grade road along y=128 m (0..256 m) with baseline vs ROAD_SMOOTH=0.6 & ROAD_CROWN_PCT=1.5
        def elev(la, lo):
            return dem.sample(la, lo, 15)

        rx = np.arange(-120.0, 380.1, 20.0)
        rla, rlo, _ = frame.enu_to_geodetic(rx, np.full_like(rx, 128.0), 0.0)
        spec = roads.Spec(7.0, "paved", False, "secondary")
        qx = np.arange(32.0, 224.1, 1.0)
        qy = np.full_like(qx, 128.0)
        qla, qlo, _ = frame.enu_to_geodetic(qx, qy, 0.0)
        qbase = elev(qla, qlo)

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0), mock.patch.object(grading, "ROAD_CROWN_PCT", 0.0):
            p_base = grading.plan_roads(frame, [(np.c_[rlo, rla], spec)], elev, fine=True, cuts=False)[0]
            g_base = grading.grade_points(qx, qy, qbase, [p_base])
            d2_base = float(np.abs(np.diff(g_base, 2)).max())
            d3_base = float(np.abs(np.diff(g_base, 3)).max())

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.6), mock.patch.object(grading, "ROAD_CROWN_PCT", 1.5):
            p_sm = grading.plan_roads(frame, [(np.c_[rlo, rla], spec)], elev, fine=True, cuts=False)[0]
            g_sm = grading.grade_points(qx, qy, qbase, [p_sm])
            d2_sm = float(np.abs(np.diff(g_sm, 2)).max())
            d3_sm = float(np.abs(np.diff(g_sm, 3)).max())

            self.assertLess(d2_sm, d2_base * 0.45)
            self.assertLess(d3_sm, d3_base * 0.25)

            # Check positive parabolic crown between road centerline and road edge
            cy_pts = np.array([128.0, 128.0 + p_sm.road_half])
            cla, clo, _ = frame.enu_to_geodetic(np.full(2, 128.0), cy_pts, 0.0)
            zc_edge = grading.grade_points(np.full(2, 128.0), cy_pts, elev(cla, clo), [p_sm])
            self.assertGreater(float(zc_edge[0] - zc_edge[1]), 0.015)

            # 3. Start offline HTTP satellite server with custom URL template + secret API key
            sat_tile_rgb = np.zeros((256, 256, 3), dtype=np.uint8)
            sat_tile_rgb[..., 0] = 62
            sat_tile_rgb[..., 1] = 118
            sat_tile_rgb[..., 2] = 52
            sat_jpg = _make_jpeg_bytes(sat_tile_rgb)
            requested_paths = []

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    requested_paths.append(self.path)
                    if f"key={secret_key}" not in self.path:
                        self.send_response(401)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(sat_jpg)))
                    self.end_headers()
                    self.wfile.write(sat_jpg)

                def log_message(self, format, *args):
                    pass

            srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
            srv_thread.start()
            self.addCleanup(srv.shutdown)
            self.addCleanup(srv.server_close)

            port = srv.server_address[1]
            url_tmpl = f"http://127.0.0.1:{port}/{{z}}/{{x}}/{{y}}.jpg?key={{apikey}}"

            # 4. Run scenery.ground.build in hybrid mode over graded terrain
            gc_dir = self.root / "gc"
            gc_dir.mkdir()
            groundcover.make_textures(str(gc_dir))
            roadtex.make_surfaces(str(gc_dir))

            n_lat = ground.LATTICE
            idx_grid = np.ones((n_lat, n_lat), dtype=np.int64)
            # Strip around y=128 m marked as road cells (0 = ASPHALT -> 1ROAD_, 1 = GRASS -> 1GRASS_)
            mid = n_lat // 2
            idx_grid[mid - 3:mid + 4, :] = 0
            surface = mock.Mock()
            surface.urban = None
            surface.gas_pads = False
            surface.classes.return_value = (idx_grid, None)
            surface.roads.return_value = ([SimpleNamespace(ids=["r1"], attrs={}, rules={})], None)
            surface.lots.return_value = []

            sp = 256.0 / ground.TEX_PX
            segs_px = np.array([[0.0, 128.0 / sp, ground.TEX_PX, 128.0 / sp]], dtype=np.float64)
            fake_road_seg = (segs_px, np.array([5.0 / sp], dtype=np.float64), np.zeros(1, dtype=np.uint8))

            part = self.root / "t_0_0.obj"
            tex_dir = self.root / "textures"
            tex_dir.mkdir()
            out_tex = tex_dir / "ground_0_0.jpg"
            paint = editorinfo.Paint(str(part), 0, 0, 64)
            grader_stub = SimpleNamespace(
                apply=lambda la, lo, z, lift=0.0, upper=False: grading.grade_points(
                    *frame.geodetic_to_enu(np.asarray(la), np.asarray(lo), 0.0)[:2], z, [p_sm], lift=lift
                ),
                plans=lambda la, lo: [p_sm],
                open_tunnels=lambda la, lo: (),
            )
            worker_fetcher = netfetch.Fetcher(offline=False)
            dem.fetcher = worker_fetcher
            state = SimpleNamespace(surface=surface, widths=None, dem=dem)
            logs = []

            ground._sat_state.clear()
            with (
                mock.patch.dict(os.environ, {
                    "BNE_GROUND_MODE": "hybrid",
                    "BNE_SAT_ZOOM": "18",
                    "M2L_SAT_PROVIDER": "custom",
                    "M2L_SAT_URL": url_tmpl,
                    "M2L_SAT_API_KEY": secret_key,
                }),
                mock.patch.object(satellite, "default_cache_dir", return_value=str(self.root / "sat_cache")),
                mock.patch.object(blockworker, "_s", state),
                mock.patch.object(blockworker, "ground", side_effect=lambda f, la, lo, z: z),
                mock.patch.object(groundcover, "materials", return_value=np.full((256, 256), "gc_meadow")),
                mock.patch.object(ground, "_paths", return_value=[]),
                mock.patch.object(ground, "_open_segments", return_value=None),
                mock.patch.object(editorinfo.Paint, "roads", return_value=None),
                mock.patch.object(ground.surfacemod, "paint_roads", side_effect=lambda cur, *a, **kw: idx_grid),
                mock.patch.object(ground.surfacemod, "_road_segments", return_value=fake_road_seg),
                mock.patch.object(ground, "_segment_looks",
                                  return_value=np.array([list(ground.ROAD_LOOKS).index("main")], dtype=np.uint8)),
                mock.patch.object(ground, "_streams", return_value=None),
                mock.patch.object(ground.leisure, "marks", return_value=None),
            ):
                P, UV, groups, _ = ground.build(
                    frame, 1, 0, 0, grader_stub, dem, 15, None, None,
                    str(gc_dir), str(gc_dir), str(out_tex), log=logs.append, paint=paint,
                )
            paint.finish()

        self.assertTrue(any(f"key={secret_key}" in p for p in requested_paths))
        self.assertIn("1ROAD", groups)
        self.assertIn("1GRASS", groups)

        # 5. Write tile OBJ + MTL (with ground tiles and bridge asphalt deck) -> convert to real KN5
        obj = make_obj.Obj(str(part))
        for prefix, tris in groups.items():
            obj.add(f"{prefix}_ground_0_0", "ground_0_0", P, UV, tris)
        deck_p = np.array([[220.0, 54.0, 108.0], [240.0, 54.0, 108.0], [240.0, 60.0, 108.0]])
        obj.add("1ROAD_deck_0_0", "asphalt", deck_p, deck_p[:, :2] / 4.0, np.array([[0, 1, 2]]))
        obj.close()

        Image.new("RGB", (64, 64), (92, 92, 94)).save(tex_dir / "asphalt_ref.png")
        part.with_suffix(".mtl").write_text(
            "newmtl ground_0_0\nmap_Kd textures/ground_0_0.jpg\n\n"
            "newmtl asphalt\nmap_Kd textures/asphalt_ref.png\n",
            encoding="utf-8",
        )
        anchor = self.root / "anchor.json"
        anchor.write_text(
            json.dumps({
                "ground_quality": "sd",
                "ground_mode": "hybrid",
                "route": [[10.0, 128.0], [246.0, 128.0]],
            }),
            encoding="utf-8",
        )
        kn5_path = self.root / "realism_e2e.kn5"
        with mock.patch.dict(os.environ, {"BNE_GROUND_MODE": "hybrid"}):
            obj_to_kn5.convert(str(part), str(kn5_path), str(anchor), parts=[str(part)], log=logs.append)

        # 6. Validate KN5 structure, AC mesh limits & physics prefixes, NM4 slots, DDS textures, and secret safety
        scan = kn5.scan(str(kn5_path))
        self.assertGreater(len(scan["meshes"]), 0)
        self.assertGreater(len(scan["textures"]), 0)
        for m in scan["meshes"]:
            self.assertLessEqual(m["vertices"], 65535)

        loaded = kn5.read(str(kn5_path))
        mesh_names = [m.name for m in kn5.walk_meshes(loaded["root"])]
        self.assertTrue(any(n.startswith("1ROAD_ground_") for n in mesh_names))
        self.assertTrue(any(n.startswith("1GRASS_ground_") for n in mesh_names))
        self.assertTrue(any(n.startswith("1ROAD_deck_") for n in mesh_names))
        self.assertTrue(all(n.startswith(("1ROAD_", "1GRASS_", "1GRAVEL_", "1KERB_", "1WALL_", "nocol_")) for n in mesh_names))

        mats = {m.name: m for m in loaded["materials"]}
        gm = mats["ground_0_0"]
        self.assertEqual(gm.shader, groundmaterial.NM4)
        self.assertEqual([slot for slot, _, _ in gm.maps], list(groundmaterial.NM4_SLOTS))
        slots = {slot: tex for slot, _, tex in gm.maps}
        self.assertEqual(slots["txDiffuse"], "ground_0_0.dds")
        self.assertEqual(slots["txMask"], "map2lap_sat_ground_0_0.dds")
        self.assertEqual(slots["txDetailR"], "map2lap_sat_asphalt.dds")
        self.assertEqual(slots["txNormalR"], "map2lap_sat_asphalt_n.dds")
        self.assertEqual(slots["txDetailG"], "map2lap_sat_verge.dds")
        self.assertEqual(slots["txNormalG"], "map2lap_sat_verge_n.dds")
        self.assertEqual(slots["txDetailB"], "map2lap_sat_micro.dds")
        self.assertEqual(slots["txNormalB"], "map2lap_sat_micro_n.dds")

        self.assertEqual(mats["asphalt"].shader, "ksMultilayer")
        tex_map = {name: raw for name, _, raw in loaded["textures"]}
        for required_tex in slots.values():
            self.assertIn(required_tex, tex_map)
            raw = tex_map[required_tex]
            if required_tex.endswith(".dds"):
                self.assertTrue(raw.startswith(b"DDS "), required_tex)
                self.assertGreater(len(raw), 128)
            else:
                self.assertTrue(raw.startswith(b"\x89PNG"), required_tex)
                self.assertGreater(len(raw), 0)
        self.assertTrue(tex_map["map2lap_sat_asphalt_deck.dds"].startswith(b"DDS "))

        # AC surfaces.ini invariant: WALL stays undefined
        self.assertIn("KEY=ROAD", make_track_folder.SURFACES)
        self.assertIn("KEY=GRASS", make_track_folder.SURFACES)
        self.assertIn("KEY=KERB", make_track_folder.SURFACES)
        self.assertIn("KEY=GRAVEL", make_track_folder.SURFACES)
        self.assertNotIn("KEY=WALL", make_track_folder.SURFACES)

        # API key never leaked into logs
        self.assertFalse(any(secret_key in line for line in logs))
        ground._sat_state.clear()


if __name__ == "__main__":
    unittest.main()
