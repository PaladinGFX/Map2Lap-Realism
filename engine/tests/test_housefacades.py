"""Portable tiled house finishes, paint choices, and original window detail overlays."""
import io
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import housefacades
from track import kn5, textures


class HouseFacadesTest(unittest.TestCase):
    def setUp(self):
        self.scan = {"materials": [kn5.Material("fac_00_1", "ksPerPixel", 0, 0, 0, [], [])],
                     "textures": [], "wall_images": {}}
        self.v = np.zeros(3, kn5.VERTEX)
        self.v["pos"] = [(100, 34, 3), (104, 34, 3), (100, 36, 3)]
        self.v["normal"] = (0, 0, 1)
        self.tri = np.array([[0, 1, 2]])

    def test_two_metres_per_repeat_and_maps_shared_across_wall_colours(self):
        def wall(colour):
            i, vertices, faces = housefacades.layer(None, self.scan, 0, "fac",
                {"facade": "larch_vertical", "facadeColour": colour}, self.v, self.tri, self.v["pos"][0])
            return self.scan["materials"][i], vertices, faces
        a, v, t = wall("cream")
        b, _, _ = wall("white")
        maps = lambda m: {key: filename for key, _, filename in m.maps}
        self.assertNotEqual(a.name, b.name)
        self.assertEqual(maps(a)["txNormal"], maps(b)["txNormal"])
        self.assertEqual(maps(a)["txDetail"], maps(b)["txDetail"])
        self.assertEqual(len(self.scan["wall_images"][maps(a)["txNormal"]]), textures.dds_size(512, 512, alpha=True))
        np.testing.assert_allclose(v["uv"][t[0]] - v["uv"][t[0, 0]], [[0, 0], [2, 0], [0, -1]])
        np.testing.assert_allclose(v["tangent"], [[1, 0, 0]] * 3)
        self.assertEqual(len(self.scan["textures"]), len(set(n for n, _, _ in self.scan["textures"])))

    def test_all_exported_facade_tiles_use_512_pixel_colour_and_normal_maps(self):
        for style in housefacades.STYLES:
            for role in ("color", "normal"):
                with self.subTest(style=style, role=role):
                    data = housefacades._dds(style, role)
                    with Image.open(io.BytesIO(data)) as image:
                        self.assertEqual(image.size, (512, 512))
                    self.assertEqual(len(data), textures.dds_size(512, 512, alpha=role == "normal"))

    def test_openings_visible_over_new_wall_and_original_slot_survives_transfer(self):
        mats = self.scan["materials"]
        slot = housefacades.openings(None, self.scan, 0, {})
        hidden = housefacades.openings(None, self.scan, slot, {"windows":"alpine"}, hidden=True)
        for i in (slot, hidden):
            self.assertTrue(housefacades.is_openings(mats[i]))
            self.assertTrue(mats[i].alpha_tested)
        self.assertEqual(housefacades.openings(None, self.scan, hidden, {}), slot)
        name = mats[slot].maps[0][2]
        with Image.open(io.BytesIO(self.scan["wall_images"][name])) as image:
            self.assertEqual(image.getpixel((6, 12))[-1], 0)
            self.assertEqual(image.getpixel((90, 330))[-1], 255)
