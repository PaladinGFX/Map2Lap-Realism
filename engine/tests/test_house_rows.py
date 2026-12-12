"""Reflow extracted residential atlas and Blender windows in the same facade rows."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import houserows
from scenery import facades
from track import kn5


def opening(x, y=2, z=0, pane=3, slot=0):
    m = np.eye(4)
    m[3, :3] = x, y, z
    return m.ravel().tolist(), facades._is_lit(1, pane), slot, pane


class HouseRowsTest(unittest.TestCase):
    def test_extracts_the_source_pane_slot_and_its_night_state_once(self):
        v = np.zeros(4, kn5.VERTEX)
        v["pos"] = [(0, 0, 0), (12, 0, 0), (12, 3, 0), (0, 3, 0)]
        v["uv"] = [(0, -.5), (1, -.5), (1, -.75), (0, -.75)]
        faces = np.array([(0, 1, 2), (0, 2, 3), (2, 1, 0), (3, 2, 0)])
        names = ["fac_00_1", "openingpanel_fac_00_1", "fac_00_1_rowglass_1", "reflow_fac_00_1",
                 "windowwall_0_hidden_openings_1"]
        scan = {"meshes":[{"renderable": True, "material":i} for i in range(len(names))],
                "materials":[SimpleNamespace(name=name, props=[("m2lFacadeSource", 0.)] if i == 4 else [])
                              for i, name in enumerate(names)]}
        pieces = [(0, (i, 0, 4), v, faces) for i in (4, 1, 2, 3)]
        rows = houserows.layouts(scan, pieces, 0, {}, None)
        self.assertEqual(len(rows), 4)
        self.assertEqual(sorted(r[3] for r in rows), [3, 4, 5, 6])
        self.assertTrue(all(slot == 0 and lit == facades._is_lit(1, pane) for _, lit, slot, pane in rows))

    def test_density_reflows_both_floors_and_preserves_a_wide_door_gap(self):
        rows = [opening(x, y) for y in (1, 4) for x in (0, 3, 6, 9, 12, 15)]
        door = np.eye(4)
        door[3, 0] = 7.5
        entrances = {1:[door.ravel().tolist()]}
        self.assertEqual(houserows.density(rows, 100, entrances), rows)
        self.assertEqual(houserows.density(rows, 0, entrances), [])
        result = houserows.density(rows, 50, entrances)
        self.assertEqual(len(result), 6)
        for floor in (1, 4):
            self.assertEqual(sum(m[13] == floor for m, *_ in result), 3)
        lower = [m[12] for m, *_ in result if m[13] == 1]
        self.assertTrue(all(abs(x-7.5)>=1 for x in lower))
        self.assertTrue(any(x%3 for x in lower))

    def test_windowless_break_and_parallel_setback_keep_their_own_runs(self):
        rows = [opening(x, 2, z) for z in (0, 1) for x in (0, 3, 12, 15)]
        result = houserows.density(rows, 50,{})
        self.assertEqual(sorted((m[12], m[14]) for m, *_ in result), [(1.5, 0), (1.5, 1), (13.5, 0), (13.5, 1)])

    def test_reflow_keeps_the_source_window_address_when_a_row_moves(self):
        rows = [opening(x) for x in (0, 3, 6, 9)]
        pairs = houserows.placements(rows, 50, {})
        self.assertEqual([(source[0][12], shown[0][12]) for source, shown in pairs], [(3, 1.5), (9, 7.5)])

    def test_removing_a_reflowed_window_keeps_its_neighbours_and_follows_a_scaled_copy(self):
        from app import housewindows, placement
        centre = np.array([100., 0., -200.])
        rows = [opening(centre[0] + x, 2, centre[2] + housewindows.MOUNT_OFFSET) for x in (0, 3, 6, 9)]
        pairs = houserows.placements(rows, 50, {})
        addresses, _ = houserows.selection(pairs, centre, [])
        _, visible = houserows.selection(pairs, centre, [addresses[0]])
        self.assertEqual(visible, [1])
        self.assertEqual(pairs[visible[0]][1][0][12], centre[0] + 7.5)
        transform = np.c_[placement.turning(90) * 2.5, [24., 0., 60.]]
        hidden = placement.house_pose({"hiddenWindows": [addresses[0]]}, transform)["hiddenWindows"]
        moved = []
        for source, _ in pairs:
            raw = placement.window_pose({"matrices": [source[0]]}, transform)["matrices"][0]
            # Re-extraction mounts windows one centimetre from the already scaled wall.
            normal = np.asarray(raw[8:11]) / np.linalg.norm(raw[8:11])
            raw[12:15] = np.asarray(raw[12:15]) - (2.5 - 1) * housewindows.MOUNT_OFFSET * normal
            moved.append(((raw, *source[1:]), source))
        _, visible = houserows.selection(moved, transform @ [*centre, 1.], hidden)
        self.assertEqual(visible, [1])

    def test_painted_quads_keep_the_atlas_sill_and_outward_winding(self):
        entry = opening(5, 2, .01, pane=3, slot=7)
        [(slot, verts, tri)] = list(houserows.painted([entry]))
        x, t, r, b, _ = facades.sheet_windows()[3]
        uv = verts["uv"] * facades.PX
        self.assertEqual(slot, 7)
        self.assertLessEqual(uv[:, 0].min(), x-28)
        self.assertGreaterEqual(uv[:, 0].max(), r+28)
        self.assertGreaterEqual(uv[:, 1].max()+facades.PX, b+12)
        for face in tri:
            a, b, c = verts["pos"][face]
            self.assertGreater(np.dot(np.cross(b-a, c-a), verts["normal"][face[0]]), 0.)
        x_world = 5 + (uv[:, 0] - (x+r) / 2) / (r-x)
        np.testing.assert_allclose(verts["pos"][:, 0], x_world)


if __name__ == "__main__":
    unittest.main()
