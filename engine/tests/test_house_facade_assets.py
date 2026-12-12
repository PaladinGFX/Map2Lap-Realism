"""Authored house finishes use one seamless colour and tangent-normal pair per material."""
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "house-facades"
STYLES = ("lime_plaster", "rough_plaster", "larch_vertical", "timber_horizontal", "rubble_stone", "brickwork")


class HouseFacadeAssetsTest(unittest.TestCase):
    def test_seamless_colour_and_unit_length_tangent_normals(self):
        for style in STYLES:
            for role in ("color", "normal"):
                with self.subTest(style=style, role=role), Image.open(ASSETS / f"{style}_{role}.png") as image:
                    self.assertEqual((image.mode, image.size), ("RGB", (1024, 1024)))
                    pixels = np.asarray(image).astype(np.float32)
                    self.assertGreater(pixels.std(axis=(0, 1)).max(), 2)
                    for scanlines in (pixels, pixels.swapaxes(0, 1)):
                        # A tiling edge must look like an ordinary neighbouring scanline in the same texture.
                        changes = np.abs(scanlines - np.roll(scanlines, 1, axis=0)).mean(axis=(1, 2))
                        self.assertLessEqual(changes[0], np.percentile(changes, 99) * 1.2 + 1)
                    if role == "normal":
                        vectors = pixels / 127.5 - 1
                        self.assertGreater(vectors[..., 2].min(), 0.)
                        np.testing.assert_allclose(np.linalg.norm(vectors, axis=2), 1., atol=.008)


if __name__ == "__main__":
    unittest.main()
