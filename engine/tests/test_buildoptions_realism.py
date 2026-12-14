"""TDD tests for realism build options, M2L7 track codes, settings privacy, file picker, server endpoints, CLI, and cache."""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "engine")]

import generator  # noqa: E402
import server  # noqa: E402
from app import buildoptions, mapcache, settings, system, trackcode  # noqa: E402


class RealismBuildOptionsTest(unittest.TestCase):
    def test_defaults_validation_and_env_roundtrip(self):
        d = buildoptions.checked({})
        self.assertEqual(d["ground_mode"], "procedural")
        self.assertEqual(d["satellite_zoom"], "auto")
        self.assertEqual(tuple(d["local_dem_paths"]), ())
        self.assertEqual(d["local_dem_feather_m"], 80.0)
        self.assertEqual(tuple(d["local_ortho_paths"]), ())
        self.assertEqual(d["road_smoothing"], 0.0)
        self.assertEqual(d["road_crown_pct"], 0.0)

        custom = buildoptions.checked({
            "ground_mode": "hybrid",
            "satellite_zoom": 18,
            "local_dem_paths": ["/tmp/a.tif", "/tmp/b.tif"],
            "local_dem_feather_m": 120.0,
            "local_ortho_paths": ["/tmp/ortho.tif"],
            "road_smoothing": 0.65,
            "road_crown_pct": 1.5,
        })
        env = buildoptions.environment(custom)
        self.assertEqual(env["BNE_GROUND_MODE"], "hybrid")
        self.assertEqual(env["BNE_SAT_ZOOM"], "18")
        self.assertEqual(env["BNE_ROAD_SMOOTH"], "0.65")
        self.assertEqual(env["BNE_ROAD_CROWN"], "1.5")
        with mock.patch.dict(os.environ, env):
            got = buildoptions.from_environment()
        self.assertEqual(got["ground_mode"], "hybrid")
        self.assertEqual(got["satellite_zoom"], 18)
        self.assertEqual(tuple(got["local_dem_paths"]), ("/tmp/a.tif", "/tmp/b.tif"))
        self.assertEqual(got["local_dem_feather_m"], 120.0)
        self.assertEqual(tuple(got["local_ortho_paths"]), ("/tmp/ortho.tif",))
        self.assertEqual(got["road_smoothing"], 0.65)
        self.assertEqual(got["road_crown_pct"], 1.5)

        for bad in (
            {"ground_mode": "realistic"},
            {"satellite_zoom": 16},
            {"satellite_zoom": True},
            {"local_dem_paths": "/tmp/a.tif"},
            {"local_dem_paths": [123]},
            {"local_dem_feather_m": -1},
            {"local_dem_feather_m": 501},
            {"local_ortho_paths": "bad"},
            {"road_smoothing": -0.1},
            {"road_smoothing": 1.5},
            {"road_crown_pct": 4.0},
            {"road_crown_pct": float("nan")},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                buildoptions.checked(bad)

    def test_m2l7_trackcode_roundtrip_and_privacy_isolation(self):
        base_info = {
            "title": "Alpine Test",
            "track_version": "0.7.6",
            "points": [[47.1, 11.4], [47.12, 11.42]],
            "width": 100.0,
        }
        # Defaults still stay M2L1- compatible
        self.assertTrue(trackcode.encode(base_info).startswith("M2L1-"))

        realism_info = {
            **base_info,
            "ground_mode": "hybrid",
            "satellite_zoom": 19,
            "road_smoothing": 0.5,
            "road_crown_pct": 1.5,
            "local_dem_paths": ["/home/private_user/lidar.tif"],
            "local_dem_feather_m": 120.0,
            "local_ortho_paths": ["/home/private_user/ortho.tif"],
            "satellite_url": "https://tiles.example.com/{z}/{x}/{y}.jpg?key={apikey}",
            "satellite_api_key": "SUPER_SECRET_API_KEY",
        }
        code = trackcode.encode(realism_info)
        self.assertTrue(code.startswith("M2L7-"))
        body = code.removeprefix("M2L7-")
        raw_payload = zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).decode("utf-8")
        self.assertNotIn("private_user", raw_payload)
        self.assertNotIn("lidar.tif", raw_payload)
        self.assertNotIn("ortho.tif", raw_payload)
        self.assertNotIn("SUPER_SECRET_API_KEY", raw_payload)
        self.assertNotIn("tiles.example.com", raw_payload)

        decoded = trackcode.decode(code)
        self.assertEqual(decoded["ground_mode"], "hybrid")
        self.assertEqual(decoded["satellite_zoom"], 19)
        self.assertEqual(decoded["road_smoothing"], 0.5)
        self.assertEqual(decoded["road_crown_pct"], 1.5)
        self.assertEqual(tuple(decoded["local_dem_paths"]), ())
        self.assertEqual(tuple(decoded["local_ortho_paths"]), ())

    def test_settings_masking_browse_geotiff_and_start_build_forwarding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sfile = root / "settings.json"
            tif = root / "test_dem.tif"
            tif.write_bytes(b"II*\x00")
            with (
                mock.patch.object(settings, "FILE", str(sfile)),
                mock.patch.object(settings, "is_ac", return_value=True),
                mock.patch.object(settings, "ac_path", return_value=str(root / "ac")),
            ):
                settings.save({
                    "satellite_provider": "custom",
                    "satellite_url": "https://tiles.example.com/{z}/{x}/{y}.png?token={apikey}",
                    "satellite_api_key": "MY_TOP_SECRET",
                })
                view = server.settings_view()
                self.assertEqual(view["satellite_provider"], "custom")
                self.assertEqual(view["satellite_url"], "https://tiles.example.com/{z}/{x}/{y}.png?token={apikey}")
                self.assertTrue(view["satellite_api_key_set"])
                self.assertNotIn("satellite_api_key", view)
                self.assertNotIn("MY_TOP_SECRET", json.dumps(view))

                with mock.patch.object(system, "pick_files", return_value=[str(tif)]):
                    self.assertEqual(server.browse_geotiffs(), [str(tif)])
                with mock.patch.object(system, "pick_files", side_effect=system.NoPicker("no dialog")):
                    with self.assertRaises(system.NoPicker):
                        server.browse_geotiffs()

            with (
                mock.patch.object(server.settings, "is_ac", return_value=True),
                mock.patch.object(server, "saved_in_editor", return_value=None),
                mock.patch.object(server.csp, "busy", return_value=False),
                mock.patch.object(server.trackcopy, "busy", return_value=False),
                mock.patch.dict(server.job, state="idle", log=[]),
                mock.patch.dict(server.running, clearing=False),
                mock.patch.dict(server.updater.state, state="idle"),
                mock.patch.object(server.threading, "Thread") as thread,
            ):
                status, ans = server.start_build(
                    "realism", "Realism", [(46, 14), (47, 15)], 100, None,
                    ground_mode="hybrid", satellite_zoom=18, local_dem_paths=[str(tif)],
                    local_dem_feather_m=100.0, road_smoothing=0.7, road_crown_pct=1.5,
                )
                self.assertEqual(status, 200)
                self.assertEqual(ans["plan"]["options"]["ground_mode"], "hybrid")
                kw = thread.call_args.kwargs["kwargs"]
                self.assertEqual(kw["ground_mode"], "hybrid")
                self.assertEqual(kw["road_smoothing"], 0.7)
                self.assertEqual(kw["road_crown_pct"], 1.5)

    def test_generator_cli_parses_realism_flags_without_leaking_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tif = Path(tmp) / "private_user_path" / "region.tif"
            tif.parent.mkdir()
            tif.write_bytes(b"II*\x00")
            logs = []
            opts = generator.cli_options(mock.Mock(
                ground_mode="hybrid",
                satellite_zoom="18",
                dem=[str(tif)],
                dem_feather=110.0,
                ortho=None,
                road_smoothing=0.5,
                road_crown=1.5,
            ))
            self.assertEqual(opts["ground_mode"], "hybrid")
            self.assertEqual(opts["satellite_zoom"], 18)
            self.assertEqual(tuple(opts["local_dem_paths"]), (str(tif),))
            self.assertEqual(opts["local_dem_feather_m"], 110.0)
            self.assertEqual(opts["road_smoothing"], 0.5)
            self.assertEqual(opts["road_crown_pct"], 1.5)
            generator.log_realism_options(opts, logs.append)
            joined = "\n".join(logs)
            self.assertIn("hybrid", joined)
            self.assertNotIn("private_user_path", joined)
            self.assertIn("region.tif", joined)

    def test_mapcache_tracks_and_clears_satellite_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            sat_file = cache / "satellite" / "esri" / "18" / "10" / "20.jpg"
            sat_file.parent.mkdir(parents=True)
            sat_file.write_bytes(b"x" * 1000)
            os.utime(sat_file, (1, 1))
            self.assertEqual(mapcache.usage(cache), (1000, 1))
            self.assertEqual(mapcache.trim(0.0000001, cache, log=lambda _: None), 0)
            self.assertFalse(sat_file.exists())


if __name__ == "__main__":
    unittest.main()
