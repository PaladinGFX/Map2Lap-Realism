"""Street-facing Blender doors fit a rectilinear opening at the threshold datum."""
import unittest

import numpy as np

from test_house_window_assets import ROOT, assert_arch_coverage, covers_opening
from app import modeldata


class DoorAssetsTest(unittest.TestCase):
    def test_closed_doors_cover_the_opening_from_the_threshold(self):
        for style in ("alpine_plank", "panelled", "cottage_door", "glazed_entry", "modern_entry",
                      "double_entry", "arched_entry"):
            with self.subTest(style=style):
                model = modeldata.load((ROOT / "assets" / "house-doors" / (style + ".glb")).read_bytes())
                roles = {mat["name"] for mat in model.materials}
                self.assertIn("frame", roles, "the leaf and its frame take the door paint")
                self.assertTrue(roles <= {"frame", "glass", "trim", "metal", "masonry"})
                self.assertEqual(len(model.instances), 1)
                self.assertEqual(len(model.primitives), len(roles))
                self.assertTrue(all(m.get("alphaMode", "OPAQUE") == "OPAQUE" for m in model.materials))
                self.assertLessEqual(sum(len(p.indices) for p in model.primitives), 100)
                np.testing.assert_allclose(model.bounds[0], [-.5, 0., 0.], atol=1e-5)
                np.testing.assert_allclose(model.bounds[1][:2], [.5, 2.], atol=1e-5)
                self.assertGreater(model.bounds[1][2], .035)
                if style == "arched_entry":
                    assert_arch_coverage(model, base=.001, spring=1.5)
                else:
                    self.assertTrue(covers_opening(model, height=(.001, 1.999)))


if __name__ == "__main__":
    unittest.main()
