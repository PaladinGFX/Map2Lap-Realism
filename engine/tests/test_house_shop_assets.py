"""Public shop and sign models mount at the wall and leave space for editable lettering."""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from app import modeldata
from scenery import houseshopassets as assets


class ShopAssetsTest(unittest.TestCase):
    def test_native_dimensions_and_material_roles(self):
        for style in (*assets.SHOPFRONTS, *assets.WALL_SIGNS, *assets.BLADES):
            with self.subTest(style=style):
                model = modeldata.load(assets.path(style).read_bytes())
                roles = {m["name"] for m in model.materials}
                low, high = np.array(model.bounds)
                self.assertAlmostEqual(low[2], 0, places=5)
                self.assertEqual(len(model.instances), 1)
                self.assertEqual(len(model.primitives), len(roles))
                self.assertLessEqual(sum(len(p.indices) for p in model.primitives), 280)
                if style in assets.SHOPFRONTS:
                    self.assertTrue({"frame", "glass"} <= roles)
                    np.testing.assert_allclose(low[:2], [-1.2, -.9], atol=1e-5)
                    np.testing.assert_allclose(high[:2], [1.2, .9], atol=1e-5)
                else:
                    self.assertIn("board", roles)
                    w, h, cy, cz, side = assets.LETTER_AREAS[style]
                    parts = [p for p in model.primitives if model.materials[p.material]["name"] == "board"]
                    points = np.vstack([p.positions for p in parts])
                    if style in assets.BLADES:
                        self.assertGreater(side, max(abs(points[:, 0])))
                        self.assertLessEqual(cz + w / 2, max(points[:, 2]))
                        self.assertGreaterEqual(cz - w / 2, min(points[:, 2]))
                    else:
                        self.assertGreater(cz, max(points[:, 2]))
                        self.assertLessEqual(w / 2, max(points[:, 0]))
                    self.assertGreaterEqual(cy - h / 2, min(points[:, 1]))
                    self.assertLessEqual(cy + h / 2, max(points[:, 1]))


if __name__ == "__main__":
    unittest.main()
