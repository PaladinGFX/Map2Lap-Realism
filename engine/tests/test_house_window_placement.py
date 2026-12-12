"""Fit shared 3D windows to the visible residential openings of an existing KN5 house."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import trackhouses
from track import kn5


class WindowPlacementTest(unittest.TestCase):
    def facade(self, u0, u1, v0, v1, width=8):
        vertices = np.zeros(4, kn5.VERTEX)
        vertices["pos"] = [(10, 4, 20), (10 + width, 4, 20), (10 + width, 7, 20), (10, 7, 20)]
        vertices["uv"] = [(u0, v1), (u1, v1), (u1, v0), (u0, v0)]
        faces = np.array([(0, 1, 2), (0, 2, 3), (2, 1, 0), (3, 2, 0)])
        return vertices, faces

    def test_repeat_crosses_texture_edge_and_double_sided_bays_get_one_model_each(self):
        from app import housewindows
        vertices, faces = self.facade(.75, 1.25, -.75, -.5)
        matrices = np.array([m for m, _ in housewindows.sites(vertices, faces, 0)]).reshape(-1, 4, 4)
        self.assertEqual(len(matrices), 2)
        np.testing.assert_allclose(np.diff(sorted(matrices[:, 3, 0])), [4])
        self.assertTrue((matrices[:, 2, 2] > 0).all())
        np.testing.assert_allclose(matrices[:, 0, 0], 101 / 1024 * 16)
        np.testing.assert_allclose(matrices[:, 1, 1], 193 / 1024 * 12)
        self.assertTrue((matrices[:, 3, 2] > 20).all())

    def test_separate_window_panel_fits_and_blank_door_bay_stays_clear(self):
        from app import housewindows
        vertices, faces = self.facade(53 / 1024, 154 / 1024, 274 / 1024 - 1, 467 / 1024 - 1, 1)
        matrices = np.array([m for m, _ in housewindows.sites(vertices, faces, 0)]).reshape(-1, 4, 4)
        self.assertEqual(len(matrices), 1)
        np.testing.assert_allclose(matrices[0, 3, :2], [10.5, 5.5])
        self.assertEqual(housewindows.sites(*self.facade(.004, .012, -.75, -.5), level=0), [])

    def test_tinted_style_reuses_the_blender_geometry(self):
        from app import housewindows, modeldata
        for style in housewindows.SHUTTERS:
            natural = modeldata.load(housewindows.glb(style, ""))
            green = modeldata.load(housewindows.glb(style, "forest"))
            for original, tinted in zip(natural.primitives, green.primitives, strict=True):
                np.testing.assert_array_equal(original.positions, tinted.positions)
            for original, tinted in zip(natural.materials, green.materials, strict=True):
                self.assertEqual(original == tinted, original["name"] not in ("frame", "shutter"))

    def test_door_paint_reaches_leaf_and_trim_but_preserves_glass_and_hardware(self):
        from app import housewindows, modeldata
        for style in housewindows.DOORS:
            natural = modeldata.load(housewindows.glb(style, ""))
            painted = modeldata.load(housewindows.glb(style, "blue"))
            for original, tinted in zip(natural.materials, painted.materials, strict=True):
                self.assertEqual(original == tinted, original["name"] not in ("frame", "trim"), style)
            self.assertEqual(any(m["name"] == "trim" for m in natural.materials), style in housewindows.TRIMMED_DOORS)

    def test_shutter_probabilities_are_70_open_20_half_open_10_closed(self):
        from unittest.mock import patch
        from app import housewindows
        with patch.object(housewindows.buildings, "_hash01", side_effect=[k / 100 for k in range(100)]):
            assigned = housewindows.binding("alpine", "", "house", [(None, True)] * 100)
        self.assertEqual(assigned["variants"], ["alpine"] * 70 + ["alpine_half"] * 20 + ["alpine_closed"] * 10)

    def test_shutter_states_are_repeatable_and_keep_the_original_night_panes(self):
        from app import housewindows
        from scenery import facades
        vertices, faces = self.facade(0, 3, -.75, -.5, width=36)
        sites = housewindows.sites(vertices, faces, level=1)
        alpine = housewindows.binding("alpine", "", 0.1, sites)
        repainted = housewindows.binding("alpine", "forest", 0.1, sites)
        self.assertEqual(alpine["variants"], repainted["variants"])
        self.assertEqual(set(alpine["variants"]), {"alpine", "alpine_half", "alpine_closed"})
        for variant, lit, (_, originally_lit) in zip(alpine["variants"], alpine["lit"], sites, strict=True):
            self.assertEqual(lit, originally_lit and variant != "alpine_closed")
        modern = housewindows.binding("modern", "", 0.1, sites)
        self.assertEqual(set(modern["variants"]), {"modern"})
        by_x = sorted(zip(modern["matrices"], modern["lit"]), key=lambda item: item[0][12])
        self.assertEqual([lit for _, lit in by_x], [facades._is_lit(1, k) for k in (3, 4, 5, 6)] * 3)

    def test_double_sided_entrance_panel_places_one_door_on_its_threshold(self):
        from app import housewindows
        vertices, faces = self.facade(.52, .98, -.98, -.52, width=1.5)
        poses = housewindows.door_sites(vertices, faces)
        self.assertEqual(len(poses), 1)
        matrix = np.array(poses[0]).reshape(4, 4)
        np.testing.assert_allclose(matrix[3, :], [10.75, 4, 20.01, 1])
        np.testing.assert_allclose(matrix[:3, :3], np.diag([1.5, 1.5, 1.5]))
        self.assertIsNone(trackhouses.problems([{"id": "a", "door": "alpine_plank", "doorColour": "forest"}]))
        self.assertIsNotNone(trackhouses.problems([{"id": "a", "door": "wood", "doorColour": "red"}]))

    def test_only_3d_styles_take_a_frame_colour(self):
        self.assertIsNone(trackhouses.problems([{"id": "a", "windows": "alpine", "windowColour": "pine"}]))
        self.assertIsNotNone(trackhouses.problems([{"id": "a", "windows": "barred", "windowColour": "pine"}]))


if __name__ == "__main__":
    unittest.main()
