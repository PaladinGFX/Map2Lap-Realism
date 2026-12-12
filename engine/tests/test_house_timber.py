"""Half-timbered editor walls keep their braces connected between actual posts and rails."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import housefacades
from track import kn5


class TimberFacadeTest(unittest.TestCase):
    def test_fill_uses_shared_limewash_and_the_joinery_has_its_own_matte_material(self):
        scan = {"materials": [kn5.Material("fac_00_1", "ksPerPixel", 0, 0, 0, [], [])], "textures": [], "wall_images": {}}
        vv = np.zeros(3, kn5.VERTEX)
        vv["pos"] = [(0, 0, 0), (2, 0, 0), (0, 3, 0)]
        vv["normal"] = (0, 0, 1)
        tri = np.array([[0, 1, 2]])
        slot, _, _ = housefacades.layer(None, scan, 0, "fac", {"facade": "timber_framing"}, vv, tri, [0, 0, 0])
        self.assertTrue(housefacades.is_timber_infill(scan["materials"][slot]))
        self.assertIn(("txDetail", 3, "m2l_wall_lime_plaster_color.dds"), scan["materials"][slot].maps)
        changed, _, _ = housefacades.layer(None, scan, slot, "stu", {"facadeColour": "cream"}, vv, tri, [0, 0, 0])
        self.assertTrue(housefacades.is_timber_infill(scan["materials"][changed]))
        beam = housefacades.timber_beams(scan)
        self.assertEqual(beam, housefacades.timber_beams(scan))
        self.assertTrue(housefacades.is_timber_beam(scan["materials"][beam]))

    def _beams(self, openings=(), doors=None, double=False):
        from app import housetimber
        verts = np.zeros(4, kn5.VERTEX)
        verts["pos"] = [(100, 4, 17), (112, 4, 17), (112, 10, 17), (100, 10, 17)]
        tri = np.array([(0, 1, 2), (0, 2, 3)])
        if double:
            tri = np.vstack((tri, tri[:, ::-1]))
        batches = list(housetimber.from_faces([(verts, tri)], [4, 7, 10], openings, doors or {}, "alpine"))
        self.assertTrue(batches)
        self.assertTrue(all(f.dtype == np.uint16 for _, f in batches))
        return np.concatenate([v["pos"] for v, _ in batches]).reshape(-1, 4, 3)

    def test_blank_walls_have_complete_braces_between_rails_in_both_storeys(self):
        members = self._beams()
        np.testing.assert_array_equal(members, self._beams(double=True))
        self.assertTrue(np.all(members[..., 2] > 17))
        faces = members[:, :, :2]
        slants, rails = [], []
        for quad in faces:
            x, y = quad.T
            bottom, top = x[y == y.min()], x[y == y.max()]
            if abs(bottom.mean() - top.mean()) > .3:
                slants.append(quad)
            elif np.ptp(x) > np.ptp(y):
                rails.append(quad)
        self.assertGreaterEqual(len(slants), 2)
        posts = [q for q in faces if np.ptp(q[:, 0]) < np.ptp(q[:, 1]) and np.ptp(q[:, 0]) <= .16]
        for q in slants:
            y = q[:, 1].min()
            x = q[q[:, 1] == y, 0].mean()
            self.assertTrue(any(r[:, 0].min() - .01 <= x <= r[:, 0].max() + .01 and
                                np.min(np.abs(r[:, 1] - y)) < .01 for r in rails))
            # The high end fits flush into a post below the eaves where a projecting fascia cannot hide it.
            ix = q[:, 1].argsort()[-2:]
            x, y = q[ix, 0], q[ix, 1]
            self.assertLess(np.ptp(x), .01)
            self.assertTrue(any(np.min(np.abs(p[:, 0] - x.mean())) < .01 and p[:, 1].min() <= y.min()
                                and p[:, 1].max() - .25 >= y.max() for p in posts))
            self.assertFalse(q[:, 1].min() < 7 < q[:, 1].max())

    def test_deep_terrain_skirt_has_no_buried_storeys_and_two_sides_share_a_draw(self):
        from app import housetimber
        verts = np.zeros(4, kn5.VERTEX)
        verts["pos"] = [(100, -12, 17), (112, -12, 17), (112, 10, 17), (100, 10, 17)]
        side = verts.copy()
        side["pos"][:, 2] = 100 - verts["pos"][:, 0] + 17
        side["pos"][:, 0] = 100
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        batches = list(housetimber.from_faces([(verts, faces), (side, faces)], [4, 7, 10], [], {}, None))
        self.assertEqual(len(batches), 1)
        self.assertGreaterEqual(batches[0][0]["pos"][:, 1].min(), 4.)

    def test_disconnected_plinth_and_upper_finish_leave_intervening_plaster_bare(self):
        from app import housetimber
        walls = []
        for lo, hi in ((0., .45), (3., 6.)):
            verts = np.zeros(4, kn5.VERTEX)
            verts["pos"] = [(0, lo, 0), (6, lo, 0), (6, hi, 0), (0, hi, 0)]
            walls.append((verts, np.array([[0, 1, 2], [0, 2, 3]])))
        [(v, _)] = list(housetimber.from_faces(walls, [0., 3., 6.], [], {}, None))
        heights = v["pos"][:, 1]
        self.assertTrue((heights <= .45).any())
        self.assertFalse(((heights > .45) & (heights < 3.)).any())

    def test_float32_storey_underedge_with_clipped_slivers_still_supports_entire_front(self):
        from app import housetimber
        h = np.float32(1624.727)
        lower = np.nextafter(h, -np.float32(np.inf))
        walls = []
        for x in (0, 3, 6, 9):
            v = np.zeros(5, kn5.VERTEX)
            v["pos"] = [(x, h, 0), (x+3, h, 0), (x+3, h+3, 0), (x, h+3, 0), (x, lower, 0)]
            walls.append((v, np.array([[0, 1, 2], [0, 2, 3], [4, 1, 0]])))
        [(v, _)] = list(housetimber.from_faces(walls, [float(lower), float(h)+3], [], {}, None))
        self.assertAlmostEqual(np.ptp(v["pos"][:, 0]), 12., places=2)
        self.assertGreater(len(v), 20)

    def test_frame_keeps_width_of_open_shutters_and_entry_clear(self):
        w = np.eye(4)
        w[3, :3] = 106, 5.65, 17.03
        d = np.eye(4)
        d[3, :3] = 102, 4., 17.03
        quads = self._beams([(w.ravel().tolist(), False, 0, 3)], {1:[d.ravel().tolist()]})
        boxes = [(105.19, 106.81, 5.11, 6.14), (101.51, 102.49, 4.01, 5.99)]
        for lo, hi, base, top in boxes:
            for quad in quads:
                self.assertFalse(quad[:, 0].min() < hi and lo < quad[:, 0].max()
                                 and quad[:, 1].min() < top and base < quad[:, 1].max())


if __name__ == "__main__":
    unittest.main()
