"""The mounted Blender windows cover the old pane and keep frame paint separate from glass."""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from app import modeldata


class WindowAssetsTest(unittest.TestCase):
    def test_alpine_shutters_have_three_visible_positions_on_the_same_mount(self):
        for state in ("closed", "half"):
            with self.subTest(state=state):
                model = modeldata.load((ROOT / "assets" / "house-windows" / f"alpine_{state}.glb").read_bytes())
                roles = {mat["name"] for mat in model.materials}
                self.assertIn("shutter", roles)
                self.assertIn("frame", roles)
                self.assertEqual(len(model.instances), 1)
                self.assertLessEqual(sum(len(p.indices) for p in model.primitives), 100)
                np.testing.assert_allclose(model.bounds[0], [-.561, -.552, 0.], atol=1e-5)
                np.testing.assert_allclose(model.bounds[1][:2], [.561, .5], atol=1e-5)
                self.assertTrue(covers_opening(model))
                if state == "closed":
                    self.assertNotIn("glass", roles)
                    self.assertTrue(covers_opening(model, extent=.419, role="shutter"))
                    self.assertAlmostEqual(model.bounds[1][2], .156, places=5)
                else:
                    self.assertIn("glass", roles)
                    self.assertFalse(covers_opening(model, extent=.419, role="shutter"))
                    self.assertGreater(model.bounds[1][2], .3)
                    self.assertLess(model.bounds[1][2], .45)

    def test_mounting_plane_materials_and_geometry_budget(self):
        for style in ("alpine", "casement", "sash", "cottage", "modern", "industrial", "arched"):
            with self.subTest(style=style):
                model = modeldata.load((ROOT / "assets" / "house-windows" / (style + ".glb")).read_bytes())
                roles = {mat["name"] for mat in model.materials}
                self.assertTrue({"frame", "glass"} <= roles <= {"frame", "glass", "trim", "shutter", "masonry"})
                low, high = map(np.array, model.bounds)
                self.assertTrue((low >= [-.851, -.581, -.0001]).all())
                self.assertTrue((high <= [.851, .581, .25]).all())
                self.assertGreater(high[2] - low[2], .025)
                self.assertLessEqual(sum(len(p.indices) for p in model.primitives), 100)
                self.assertEqual(len(model.instances), 1)
                self.assertEqual(len(model.primitives), len(roles))
                self.assertTrue(all(m.get("alphaMode", "OPAQUE") == "OPAQUE" for m in model.materials))
                if style == "arched":
                    assert_arch_coverage(model, base=-.499, spring=0.)
                else:
                    self.assertTrue(covers_opening(model), "old window shows through the mounted model")


def covers_opening(model, *, extent=.499, height=None, role=None):
    """Sample front-facing GLB triangles across the old painted opening, including its corners. Pure."""
    xy = np.linspace(-extent, extent, 17)
    samples = np.stack(np.meshgrid(xy, np.linspace(*height, 17) if height else xy), axis=-1)
    return covered_samples(model, samples.reshape(-1, 2), role).all()


def assert_arch_coverage(model, *, base, spring):
    """Check both the filled arch and its two open upper corners against the mounted half-circle."""
    x = np.linspace(-.499, .499, 61)
    y = np.linspace(base, spring + .499, 91)
    points = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2)
    angles = np.linspace(np.pi, 0, 11)
    top = np.interp(points[:, 0], .5 * np.cos(angles), spring + .5 * np.sin(angles))
    np.testing.assert_array_equal(covered_samples(model, points), points[:, 1] <= top)


def covered_samples(model, samples, role=None):
    """Return whether each XY sample is covered by a front-facing GLB triangle. Pure."""
    covered = np.zeros(len(samples), bool)
    for instance in model.instances:
        for idx in instance.primitives:
            part = model.primitives[idx]
            if role and model.materials[part.material]["name"] != role:
                continue
            pts = part.positions @ instance.transform[:3, :3].T + instance.transform[:3, 3]
            for tri in pts[part.indices, :2]:
                edges = np.roll(tri, -1, axis=0) - tri
                if np.linalg.det(edges[:2]) <= 1e-10:
                    continue
                offset = samples[:, None, :] - tri
                sides = edges[:, 0] * offset[:, :, 1] - edges[:, 1] * offset[:, :, 0]
                covered |= (sides >= -1e-8).all(axis=1)
    return covered


if __name__ == "__main__":
    unittest.main()
