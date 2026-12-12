"""Chimneys attach to the chosen roof surface and keep their proportions on a pitch."""
import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import housechimneys, trackhouses


class ChimneyTest(unittest.TestCase):
    def test_pitched_seat_and_three_distinct_shapes(self):
        points = np.array([[-3, 5, -3], [3, 8, -3], [3, 8, 3], [-3, 5, 3]], dtype=float)
        roof = points[[[0, 2, 1], [0, 3, 2]]]
        seat = housechimneys.seat(roof, [1, -.5], 1.)
        np.testing.assert_allclose(seat[:3], [1, 7, -.5])
        counts = set()
        for style in housechimneys.STYLES:
            parts = housechimneys.geometry(style, seat, 1.)
            xyz = np.vstack([v["pos"] for _, v, _ in parts])
            self.assertLess(xyz[:, 1].min(), seat[1])
            self.assertGreater(xyz[:, 1].max(), seat[1] + .7)
            counts.add(sum(len(t) for _, _, t in parts))
        self.assertEqual(len(counts), 3)
        self.assertIsNotNone(housechimneys.seat(roof, [3, 3], 1.))


    def test_select_reposition_and_remove_a_transferred_stack(self):
        import tempfile
        from test_house_storeys import StoreyTest
        source, listing = StoreyTest().house()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "track.kn5")
            path.touch()
            placed, listed = trackhouses.extend(path, source, listing, [{"id": "t#0", "chimney": "brick",
                                                                         "chimneyAt": [3., -.5]}])
            detail = listed["t"]["details"][0]
            self.assertEqual(detail["chimney"], "brick")
            np.testing.assert_allclose(detail["chimneyAt"], [3., -.5])
            raised, listed = trackhouses.extend(path, placed, listed, [{"id": "t#0", "addedFloors": 1}])
            with path.open("rb") as f:
                stacks = [v for _, (i, _, _), v, _ in trackhouses._pieces(f, raised, listed["t"], [0])
                          if raised["materials"][raised["meshes"][i]["material"]].name.startswith(housechimneys.PREFIX)]
            self.assertGreater(max(v["pos"][:, 1].max() for v in stacks), 10.)
            cleared, listed = trackhouses.extend(path, raised, listed, [{"id": "t#0", "chimney": "none"}])
            self.assertNotIn("chimneyAt", listed["t"]["details"][0])
            self.assertFalse(any(cleared["materials"][cleared["meshes"][i]["material"]].name.startswith(housechimneys.PREFIX)
                                 for i, _, _ in listed["t"]["faces"][0]))
