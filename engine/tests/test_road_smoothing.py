"""Road longitudinal spline smoothing, Hermite grading, parabolic crown, C2 skirts, and LiDAR banking."""
import os
import subprocess
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import fast  # noqa: E402
import grading  # noqa: E402
import mapcells  # noqa: E402
import roads  # noqa: E402
from test_grading import FakeMD  # noqa: E402
from test_roads import FRAME, LAT, LON, features  # noqa: E402


class EnvContractTest(unittest.TestCase):
    def test_defaults_and_clamping(self):
        self.assertEqual(grading.ROAD_SMOOTH, 0.0)
        self.assertEqual(grading.ROAD_CROWN_PCT, 0.0)
        engine_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for smooth_in, smooth_out, crown_in, crown_out in [
            ("-0.5", 0.0, "-1.0", 0.0),
            ("0.5", 0.5, "1.5", 1.5),
            ("2.5", 1.0, "5.0", 3.0),
        ]:
            env = dict(os.environ, BNE_ROAD_SMOOTH=smooth_in, BNE_ROAD_CROWN=crown_in)
            out = subprocess.check_output(
                [sys.executable, "-c", "import grading; print(grading.ROAD_SMOOTH, grading.ROAD_CROWN_PCT)"],
                cwd=engine_dir, env=env, text=True,
            ).strip().split()
            self.assertAlmostEqual(float(out[0]), smooth_out)
            self.assertAlmostEqual(float(out[1]), crown_out)


class StaircaseAndCrestSmoothingTest(unittest.TestCase):
    @staticmethod
    def _stair_elev(grade=0.08, cell=30.0):
        def elev(la, lo):
            e, _n, _ = FRAME.geodetic_to_enu(np.asarray(la), np.asarray(lo), np.zeros(np.shape(la)))
            e = np.asarray(e, np.float64)
            return 100.0 + grade * cell * np.floor(e / cell)
        return elev

    def test_native_spline_suppresses_30m_staircase_and_respects_vcurv(self):
        step = 2.0
        s = np.arange(0.0, 500.1, step)
        z_stair = 100.0 + 0.08 * 30.0 * np.floor(s / 30.0)
        raw_d2 = float(np.abs(np.diff(z_stair, 2) / (step ** 2)).max())
        raw_d3 = float(np.abs(np.diff(z_stair, 3) / (step ** 3)).max())
        for strength in (0.5, 1.0):
            sm = np.asarray(
                fast._ef.smooth_profile_spline(z_stair, step, strength, 0.012, 0.35, False, False, None),
                np.float64,
            )
            self.assertEqual(len(sm), len(z_stair))
            d2 = float(np.abs(np.diff(sm, 2) / (step ** 2)).max())
            d3 = float(np.abs(np.diff(sm, 3) / (step ** 3)).max())
            self.assertLessEqual(d2, 0.012 + 1e-6)
            self.assertLess(d2, raw_d2 * 0.05)
            self.assertLess(d3, raw_d3 * 0.01)

    def test_plan_roads_reduces_staircase_accel_and_jerk_vs_baseline(self):
        x = np.arange(0.0, 500.1, 20.0)
        la, lo, _ = FRAME.enu_to_geodetic(x, np.zeros_like(x), 0.0)
        elev = self._stair_elev(0.08, 30.0)
        qx = np.arange(80.0, 420.1, 1.0)
        qy = np.zeros_like(qx)
        qla, qlo, _ = FRAME.enu_to_geodetic(qx, qy, 0.0)
        base = elev(qla, qlo)

        for cls, kind in [("track", "dirt"), ("residential", "paved"), ("secondary", "paved")]:
            sp = roads.Spec(7.0, kind, False, cls)
            with self.subTest(cls=cls):
                with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
                    p0 = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], elev, cuts=False)[0]
                    g0 = grading.grade_points(qx, qy, base, [p0])
                    d2_0 = float(np.abs(np.diff(g0, 2)).max())
                    d3_0 = float(np.abs(np.diff(g0, 3)).max())
                for smooth in (0.5, 1.0):
                    with mock.patch.object(grading, "ROAD_SMOOTH", smooth):
                        ps = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], elev, cuts=False)[0]
                        self.assertIsNotNone(ps.tangents)
                        gs = grading.grade_points(qx, qy, base, [ps])
                        d2_s = float(np.abs(np.diff(gs, 2)).max())
                        d3_s = float(np.abs(np.diff(gs, 3)).max())
                        self.assertLess(d2_s, d2_0 * 0.35, f"{cls} smooth={smooth}: d2 {d2_s} vs {d2_0}")
                        self.assertLess(d3_s, d3_0 * 0.25, f"{cls} smooth={smooth}: d3 {d3_s} vs {d3_0}")

    def test_parabolic_crest_and_valley_compression_preserved(self):
        step = 2.0
        s = np.arange(0.0, 400.1, step)
        crest = 100.0 - 0.0006 * (s - 200.0) ** 2
        valley = 100.0 + 0.0006 * (s - 200.0) ** 2
        mid = len(s) // 2

        for name, profile in [("crest", crest), ("valley", valley)]:
            with self.subTest(shape=name):
                for strength in (0.5, 1.0):
                    sm = np.asarray(
                        fast._ef.smooth_profile_spline(profile, step, strength, 0.012, 0.35, False, False, None),
                        np.float64,
                    )
                    self.assertAlmostEqual(float(sm[mid]), float(profile[mid]), delta=0.03)
                    self.assertLess(float(np.abs(sm - profile).max()), 0.05)

        # Also through plan_roads on a secondary road: Gaussian baseline flattens by >1 m, spline keeps it
        la, lo, _ = FRAME.enu_to_geodetic(s, np.zeros_like(s), 0.0)
        sp = roads.Spec(8.0, "paved", False, "secondary")

        def crest_elev(lat, lon):
            e, _n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
            return 100.0 - 0.002 * (np.asarray(e) - 200.0) ** 2

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            p0 = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], crest_elev, cuts=False)[0]
            self.assertGreater(100.0 - float(p0.z.max()), 0.8)
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            p1 = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], crest_elev, cuts=False)[0]
            self.assertLess(abs(100.0 - float(p1.z.max())), 0.03)


class AnchorInvarianceTest(unittest.TestCase):
    def test_native_anchor_start_end_and_mask_exact(self):
        step = 2.0
        s = np.arange(0.0, 200.1, step)
        z = 100.0 + 0.05 * s + 1.5 * np.sin(s / 10.0)
        z[0] = 102.0
        z[40] = 107.0
        z[-1] = 108.0
        mask = np.zeros(len(s), dtype=bool)
        mask[40] = True
        sm = np.asarray(
            fast._ef.smooth_profile_spline(z, step, 1.0, 0.012, 0.35, True, True, mask),
            np.float64,
        )
        self.assertAlmostEqual(float(sm[0]), 102.0, delta=1e-9)
        self.assertAlmostEqual(float(sm[40]), 107.0, delta=1e-9)
        self.assertAlmostEqual(float(sm[-1]), 108.0, delta=1e-9)
        # Non-pinned interior (beyond the pin's transition length) is much smoother than input
        self.assertLess(float(np.abs(np.diff(sm[60:90], 3)).max()), float(np.abs(np.diff(z[60:90], 3)).max()) * 0.1)

    def test_abutments_portals_and_pins_exact_under_road_smooth(self):
        x = np.arange(0.0, 120.1, 4.0)
        la, lo, _ = FRAME.enu_to_geodetic(x, np.zeros_like(x), 0.0)
        sp = roads.Spec(7.0, "paved", False, "secondary")

        def bumpy_elev(lat, lon):
            e, _n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
            e = np.asarray(e)
            return 100.0 + 0.04 * e + 0.6 * np.sin(e / 6.0)

        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            # Pinned junction ends
            p_pin = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], bumpy_elev, pins=[(103.5, 109.2)], cuts=False)[0]
            self.assertAlmostEqual(float(p_pin.z[0]), 103.5, delta=1e-3)
            self.assertAlmostEqual(float(p_pin.z[-1]), 109.2, delta=1e-3)

            # Bridge abutments: fill_abutment recovers the approach's grade line, and spline smoothing pins that end
            def bank_elev(lat, lon):
                e, _n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
                e = np.asarray(e)
                return np.where(e < 10.0, 96.0 + 0.4 * e, 100.0 + 0.02 * e)

            p_abut = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], bank_elev, abut=[(True, False)], cuts=False)[0]
            self.assertAlmostEqual(float(p_abut.z[0]), 100.0, delta=0.05)

            # Solved tunnel portal (mountain ridge over tunnel section between two daylight ends)
            f = features([[(-100., 0.), (0., 0.)], [(0., 0.), (120., 0.)], [(120., 0.), (220., 0.)]],
                         ["secondary", "secondary", "secondary"],
                         levels=[(1, -1.0)], flags=[(1, "is_tunnel")])

            def portal_elev(lat, lon):
                e, _n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
                e = np.asarray(e)
                return 100.0 + np.maximum(0.0, 35.0 - np.abs(e - 60.0) * 0.6)

            g = grading.Grader(FRAME, FakeMD(f), portal_elev)
            plans = dict(g._cell_plans(mapcells.cell_of(LAT, LON)))
            p_ground = plans[str(f.ids[0])]
            self.assertIsNotNone(p_ground.portals[1])
            self.assertAlmostEqual(float(p_ground.z[-1]), 100.0, delta=0.1)


class HermiteContinuityTest(unittest.TestCase):
    def test_hermite_tangents_properties(self):
        x = np.arange(0.0, 41.0, 4.0)
        xy = np.c_[x, np.zeros_like(x)]
        # Linear exact
        t_lin = np.asarray(fast._ef.hermite_tangents(xy, 10.0 + 0.06 * x))
        np.testing.assert_allclose(t_lin, 0.06, atol=1e-12)
        # Local extremum slope == 0, monotone step never overshoots
        z_step = np.where(x < 20.0, 100.0, 102.0)
        t_step = np.asarray(fast._ef.hermite_tangents(xy, z_step))
        self.assertTrue((t_step >= -1e-12).all())
        z_peak = 100.0 - 0.01 * (x - 20.0) ** 2
        t_peak = np.asarray(fast._ef.hermite_tangents(xy, z_peak))
        self.assertAlmostEqual(float(t_peak[5]), 0.0, places=9)

    def test_grade_points_c1_across_plan_knots_and_tile_seams(self):
        x = np.arange(-80.0, 80.1, 4.0)
        z = 100.0 - 0.002 * x ** 2
        xy = np.c_[x, np.zeros_like(x)]
        p_lin = grading.Plan(xy, z, 6.0, road_half=4.0)
        p_sm = grading.Plan(xy, z, 6.0, road_half=4.0)
        p_sm.rid = 1
        p_sm.tangents = np.asarray(fast._ef.hermite_tangents(xy, z))

        px = np.arange(-40.0, 40.01, 0.25)
        py = np.zeros_like(px)
        base = 100.0 - 0.002 * px ** 2

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            g_lin = grading.grade_points(px, py, base, [p_lin])
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            g_sm = grading.grade_points(px, py, base, [p_sm])
            # Also verify trim_plan across x = 0 seam keeps identical C1 surface
            pieces = grading.trim_plan(p_sm, (-80, -20, 0, 20)) + grading.trim_plan(p_sm, (0, -20, 80, 20))
            g_trim = grading.grade_points(px, py, base, pieces)

        d3_lin = float(np.abs(np.diff(g_lin, 3) / (0.25 ** 3)).max())
        d3_sm = float(np.abs(np.diff(g_sm, 3) / (0.25 ** 3)).max())
        self.assertLess(d3_sm, d3_lin * 0.25)
        np.testing.assert_allclose(g_sm, g_trim, atol=1e-9)


class CrownTest(unittest.TestCase):
    def test_parabolic_crown_shape_and_exclusions(self):
        x = np.arange(0.0, 120.1, 4.0)
        la, lo, _ = FRAME.enu_to_geodetic(x, np.zeros_like(x), 0.0)
        elev = lambda lat, lon: np.full(np.shape(lat), 100.0)

        with mock.patch.object(grading, "ROAD_CROWN_PCT", 2.0):
            sp = roads.Spec(8.0, "paved", False, "secondary")
            plan = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], elev, cuts=False)[0]
            rh = plan.road_half
            expected_center_rise = (2.0 / 100.0) * rh * 0.5

            ys = np.array([-6.0, -rh, -rh / 2.0, 0.0, rh / 2.0, rh, 6.0])
            xs = np.full_like(ys, 60.0)
            got = grading.grade_points(xs, ys, np.full_like(ys, 100.0), [plan])
            self.assertAlmostEqual(float(got[3] - 100.0), expected_center_rise, delta=1e-3)
            self.assertAlmostEqual(float(got[2] - 100.0), expected_center_rise * 0.75, delta=1e-3)
            self.assertAlmostEqual(float(got[4] - 100.0), expected_center_rise * 0.75, delta=1e-3)
            self.assertAlmostEqual(float(got[1] - 100.0), 0.0, delta=1e-3)
            self.assertAlmostEqual(float(got[5] - 100.0), 0.0, delta=1e-3)
            self.assertAlmostEqual(float(got[0] - 100.0), 0.0, delta=1e-3)
            self.assertAlmostEqual(float(got[6] - 100.0), 0.0, delta=1e-3)

            # UNGRADED raceway stays 0 crown
            race_sp = roads.Spec(10.0, "paved", False, "raceway")
            race_plan = grading.plan_roads(FRAME, [(np.c_[lo, la], race_sp)], elev, cuts=False)[0]
            got_race = grading.grade_points(xs, ys, np.full_like(ys, 100.0), [race_plan])
            np.testing.assert_allclose(got_race, 100.0, atol=1e-6)

            # Faded to zero approaching bridge abutment (EndRow flush)
            abut_plan = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], elev, abut=[(True, False)], cuts=False)[0]
            got_end = grading.grade_points(np.zeros(3), np.array([-rh, 0.0, rh]), np.full(3, 100.0), [abut_plan])
            np.testing.assert_allclose(got_end, 100.0, atol=1e-3)
            got_mid = grading.grade_points(np.full(2, 60.0), np.array([0.0, rh]), np.full(2, 100.0), [abut_plan])
            self.assertAlmostEqual(float(got_mid[0] - got_mid[1]), expected_center_rise, delta=1e-3)

            # Suppressed on banked curve
            bank_plan = grading.Plan(np.c_[x, np.zeros_like(x)], np.full_like(x, 100.0), 6.0, road_half=4.0)
            bank_plan.bank = np.full_like(x, 0.05)
            bank_plan.crown = np.zeros_like(x)
            got_bank = grading.grade_points(np.array([60.0, 60.0]), np.array([0.0, 4.0]), np.full(2, 100.0), [bank_plan])
            self.assertAlmostEqual(float(got_bank[0]), 100.0, delta=1e-4)
            self.assertAlmostEqual(float(got_bank[1]), 100.0 + 0.05 * 4.0, delta=1e-4)
            # Even if non-zero crown is handed directly to Rust grade_points alongside bank >= 0.02, Rust suppresses it
            got_native = np.asarray(fast._ef.grade_points(
                np.array([60.0]), np.array([0.0]), np.array([100.0]),
                np.array([[56.0, 0.0], [60.0, 0.0]]), np.array([[60.0, 0.0], [64.0, 0.0]]),
                np.array([100.0, 100.0]), np.array([100.0, 100.0]),
                np.array([6.0, 6.0]), np.array([4.0, 4.0]), np.array([1, 1], np.int64),
                np.array([0, 0], np.uint8), np.full((2, 6), np.nan),
                np.array([0.05, 0.05]), np.array([0.05, 0.05]),
                0.0, 2.0, 5.0, 12.0, 4.0, 16.0, 1.5, 0.8, 2.0, 2.0, False, 0.4, 2.0, 2.0, 2.0, 2.0,
                crown=np.array([0.02, 0.02]),
            ))
            self.assertAlmostEqual(float(got_native[0]), 100.0, delta=1e-6)

    def test_tunnel_portal_fades_crown_to_zero(self):
        with mock.patch.object(grading, "ROAD_CROWN_PCT", 2.0):
            f = features([[(-100., 0.), (0., 0.)], [(0., 0.), (120., 0.)], [(120., 0.), (220., 0.)]],
                         ["secondary", "secondary", "secondary"],
                         levels=[(1, -1.0)], flags=[(1, "is_tunnel")])

            def portal_elev(lat, lon):
                e, _n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
                e = np.asarray(e)
                return 100.0 + np.maximum(0.0, 35.0 - np.abs(e - 60.0) * 0.6)

            g = grading.Grader(FRAME, FakeMD(f), portal_elev)
            plans = dict(g._cell_plans(mapcells.cell_of(LAT, LON)))
            p_ground = plans[str(f.ids[0])]
            self.assertIsNotNone(p_ground.portals[1])
            px, py = p_ground.xy[-1]
            got_end = grading.grade_points(np.array([px, px]), np.array([py, py + p_ground.road_half]),
                                           np.full(2, 100.0), [p_ground])
            np.testing.assert_allclose(got_end, 100.0, atol=1e-3)

    def test_crown_fade_has_no_knot_step(self):
        x = np.arange(0.0, 120.1, 4.0)
        p = grading.Plan(np.c_[x, np.zeros_like(x)], np.full_like(x, 100.0), 6.0, road_half=4.0)
        # Varying bank rising smoothly from 0% to 4% across x = 20..80 m
        p.bank = np.clip((x - 20.0) / 60.0, 0.0, 1.0) * 0.04
        qx = np.arange(10.0, 110.1, 0.25)
        with mock.patch.object(grading, "ROAD_SMOOTH", 0.6), mock.patch.object(grading, "ROAD_CROWN_PCT", 1.5):
            z = grading.grade_points(qx, np.zeros_like(qx), np.full_like(qx, 100.0), [p])
        d2 = float(np.abs(np.diff(z, 2) / (0.25 ** 2)).max())
        self.assertLess(d2, 3e-3)
        # Strictly monotone non-increasing centerline height from full crown (100 + 0.03) to banked flat (100.0)
        self.assertGreater(float(z[0]), 100.025)
        self.assertAlmostEqual(float(z[-1]), 100.0, delta=1e-4)
        self.assertTrue((np.diff(z) <= 1e-6).all())


class QuinticSkirtTest(unittest.TestCase):
    def test_c2_quintic_skirt_on_40_deg_hillside_and_wall_preservation(self):
        x = np.arange(-100.0, 100.1, 4.0)
        p = grading.Plan(np.c_[x, np.zeros_like(x)], np.full_like(x, 100.0), 4.5, road_half=3.5)
        slope40 = np.tan(np.radians(40.0))
        py = np.arange(0.0, 32.1, 0.25)
        px = np.zeros_like(py)
        base = 100.0 - slope40 * py
        seam = int(np.argmin(np.abs(py - 4.5)))

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            z_base = grading.grade_points(px, py, base, [p])
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            z_c2 = grading.grade_points(px, py, base, [p])

        d2_base = np.abs(np.diff(z_base, 2) / (0.25 ** 2))
        d2_c2 = np.abs(np.diff(z_c2, 2) / (0.25 ** 2))
        self.assertLess(float(d2_c2[seam - 1:seam + 2].max()), float(d2_base[seam - 1:seam + 2].max()) * 0.2)
        self.assertLess(float(d2_c2.max()), float(d2_base.max()) * 0.75)

        # Embankment over flat valley has gentler roadside slope than baseline
        flat_base = np.where(py > 4.5, 92.0, 100.0)
        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            zf0 = grading.grade_points(px, py, flat_base, [p])
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            zf1 = grading.grade_points(px, py, flat_base, [p])
        self.assertLess(float(np.abs(np.diff(zf1) / 0.25).max()), float(np.abs(np.diff(zf0) / 0.25).max()) * 0.75)

        # Preserved switchback/wall separation when ROAD_SMOOTH=1.0
        low = grading.Plan(np.c_[x, np.zeros_like(x)], np.full_like(x, 100.0), 7.0, road_half=4.0)
        high = grading.Plan(np.c_[x[::-1], np.full_like(x, 8.5)], np.full_like(x, 106.0), 7.0, road_half=4.0)
        low.rid = high.rid = 42
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0), mock.patch.object(grading, "ROAD_CROWN_PCT", 1.5):
            y_sw = np.array([-3.0, 0.0, 3.0, 5.5, 8.5, 11.5])
            res = grading.grade_points(np.full(len(y_sw), 20.0), y_sw, np.full(len(y_sw), 103.0), [low, high])
            np.testing.assert_allclose(res[[0, 2, 3, 5]], [100.0, 100.0, 106.0, 106.0], atol=0.025)

        # Preserved retaining-wall cut (beff - target > WALL_CUT_M) under ROAD_SMOOTH=1.0
        wy = np.arange(4.5, 9.1, 0.25)
        wbase = np.where(wy > 5.0, 105.0, 100.0)
        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            w0 = grading.grade_points(np.zeros_like(wy), wy, wbase, [p])
        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            w1 = grading.grade_points(np.zeros_like(wy), wy, wbase, [p])
        np.testing.assert_allclose(w1, w0, atol=1e-9)


class LidarBankExtensionTest(unittest.TestCase):
    def test_smooth_bank_classes_enabled_on_lidar_and_rejects_noisy_edges(self):
        x = np.arange(-200.0, 200.1, 20.0)
        la, lo, _ = FRAME.enu_to_geodetic(x, np.zeros_like(x), 0.0)
        sp = roads.Spec(8.0, "paved", False, "secondary")

        def tilted(lat, lon):
            _e, n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
            return 100.0 + 0.04 * np.asarray(n)

        def noisy(lat, lon):
            _e, n, _ = FRAME.geodetic_to_enu(np.asarray(lat), np.asarray(lon), np.zeros(np.shape(lat)))
            n = np.asarray(n)
            return 100.0 + 0.04 * n + np.where(np.abs(n) > 1.5, 1.5, 0.0)

        with mock.patch.object(grading, "ROAD_SMOOTH", 0.0):
            p0 = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], tilted, fine=True, cuts=False)[0]
            self.assertIsNone(p0.bank)

        with mock.patch.object(grading, "ROAD_SMOOTH", 1.0):
            p1 = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], tilted, fine=True, cuts=False)[0]
            self.assertIsNotNone(p1.bank)
            self.assertAlmostEqual(float(np.median(p1.bank)), 0.04, delta=0.004)
            p_bad = grading.plan_roads(FRAME, [(np.c_[lo, la], sp)], noisy, fine=True, cuts=False)[0]
            self.assertIsNone(p_bad.bank)


if __name__ == "__main__":
    unittest.main()
