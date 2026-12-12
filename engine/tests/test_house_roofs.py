"""Roof finishes follow the slope and reuse their texture pair across houses and colours."""
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import trackhouses, trackview


class HouseRoofsTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name, "roof.kn5")
        self.path.touch()
        from test_house_storeys import StoreyTest
        source, listing = StoreyTest().house()
        self.scan, self.objects = trackhouses.extend(self.path, source, listing, [{"id": "t#0", "roof": "gabled"}])

    def roofs(self, scan, objects):
        with self.path.open("rb") as f:
            return [(scan["materials"][scan["meshes"][i]["material"]], v, tri)
                    for _, (i, _, _), v, tri in trackhouses._pieces(f, scan, objects["t"], [0])
                    if trackhouses._family(scan, i) in trackhouses.ROOFS]

    def test_retained_and_replaced_roofs_tile_downslope_and_keep_material_after_transfer(self):
        for shape in (None, "hipped"):
            edit = {"id": "t#0", "roofMaterial": "clay_tile"}
            if shape:
                edit["roof"] = shape
            scan, objects = trackhouses.extend(self.path, self.scan, self.objects, [edit])
            [(material, v, tri)] = self.roofs(scan, objects)
            desc = trackview._material(material)
            self.assertEqual(desc["normal_texture"], "m2l_roof_clay_tile_normal.dds")
            for face in tri:
                p, uv = v["pos"][face], v["uv"][face]
                if np.ptp(p[:, 1]) < .01:
                    continue
                for a, b in ((0, 1), (1, 2), (2, 0)):
                    if abs(p[a, 1] - p[b, 1]) < 1e-5:
                        self.assertAlmostEqual(uv[a, 1], uv[b, 1], places=4)
                    self.assertAlmostEqual(np.linalg.norm(uv[a] - uv[b]) * 2, np.linalg.norm(p[a] - p[b]), places=4)
                self.assertLess(uv[p[:, 1].argmax(), 1], uv[p[:, 1].argmin(), 1])
            tiled = sum(n.startswith("m2l_roof_") for n, _, _ in scan["textures"])
            self.assertEqual(tiled, 2)
            result, listing = trackhouses.extend(self.path, scan, objects, [{"id": "t#0", "roofColour": "grey", "roof": "flat"}])
            [(painted, _, _)] = self.roofs(result, listing)
            actual = trackview._material(painted)
            self.assertEqual(actual["texture"], desc["texture"])
            self.assertEqual(actual["normal_texture"], desc["normal_texture"])
            self.assertNotEqual(actual["facade_tint"], desc["facade_tint"])
            self.assertEqual(sum(n.startswith("m2l_roof_") for n, _, _ in result["textures"]), 2)

    def test_all_six_roofs_export_512_pixel_colour_and_tangent_normals(self):
        for style in ("clay_tile", "wood_shingle", "standing_seam", "slate", "gravel", "thatch"):
            with self.subTest(style=style):
                scan, objects = trackhouses.extend(self.path, self.scan, self.objects, [{"id": "t#0", "roofMaterial": style}])
                [(material, _, _)] = self.roofs(scan, objects)
                desc = trackview._material(material)
                for key in ("texture", "normal_texture"):
                    with Image.open(io.BytesIO(scan["wall_images"][desc[key]])) as image:
                        self.assertEqual(image.size, (512, 512))
