"""Generated storefront atlas placements and portable shopfront model bindings."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import houseshopfronts, housewindowbank, placement
from scenery import facades
from track import kn5, objectlist
from test_trackcopy import Base, IDENTITY, material


def wall():
    """One double-sided shop bay strip with the generator's ground floor UV range. Pure."""
    v = np.zeros(4, kn5.VERTEX)
    v["pos"] = [(0, 0, 0), (12, 0, 0), (12, 4, 0), (0, 4, 0)]
    v["uv"] = [(0, -.25), (1, -.25), (1, -.5), (0, -.5)]
    faces = np.array([(0, 1, 2), (0, 2, 3), (2, 1, 0), (3, 2, 0)], dtype="<u2")
    materials = [kn5.Material(name, "ksPerPixel", 0, 0, 0, [], [("txDiffuse", 0, name + ".dds")])
                 for name in ("shp_00_1", "fac_00_1")]
    scan = {"materials": materials, "meshes": [{"renderable": True, "material": slot} for slot in (0, 1)]}
    return scan, v, faces


class ShopfrontTest(unittest.TestCase):
    def test_only_shop_panes_get_fitted_frames_and_the_source_night_pattern(self):
        scan, v, faces = wall()
        pieces = [(k, (slot, 0, 4), v, faces) for k, slot in ((1, 0), (0, 1), (0, 0))]
        sites = sorted(houseshopfronts.sites(scan, pieces, 0), key=lambda site: site[0][12])
        self.assertEqual(len(sites), 4)
        for i, (raw, lit) in enumerate(sites):
            matrix = np.array(raw).reshape(4, 4)
            self.assertAlmostEqual(matrix[3, 0], 1.5 + 3 * i)
            self.assertAlmostEqual(matrix[3, 2], .01)
            self.assertAlmostEqual(matrix[0, 0] * 2.4, 12 * 200 / 1024)
            self.assertAlmostEqual(matrix[1, 1] * 1.8, 16 * 180 / 1024)
            self.assertTrue(matrix[2, 2] > 0)
            self.assertEqual(lit, facades._is_lit(1, 2 * i + 1))

    def test_source_paint_is_reversible_and_another_style_reuses_the_same_backing(self):
        scan, v, faces = wall()
        sites = houseshopfronts.sites(scan, [(0, (0, 0, 4), v, faces)], 0)
        slot, backing = houseshopfronts.surface(scan, 0, v)
        scan["meshes"].append({"material": slot, "renderable": True})
        self.assertEqual(scan["materials"][slot].maps, scan["materials"][0].maps)
        np.testing.assert_array_equal(backing["uv"][:, 1], v["uv"][:, 1] + .5)
        self.assertEqual(houseshopfronts.sites(scan, [(0, (2, 0, 4), backing, faces)], 0), sites)
        again, vertices = houseshopfronts.surface(scan, slot, backing)
        self.assertEqual(slot, again)
        self.assertIs(vertices, backing)
        original, restored = houseshopfronts.surface(scan, slot, backing, original=True)
        self.assertEqual(original, 0)
        np.testing.assert_array_equal(restored, v)

    def test_bound_shopfront_moves_with_its_house_and_survives_transfer(self):
        matrix = np.eye(4).ravel().tolist()
        bind = {"model": "shop_picture", "colour": "blue", "matrices": [matrix], "lit": [True]}
        objects = {"t": {"details": [{}]}}
        saved = housewindowbank.listed(objects, {"t#0/shop": {**bind, "owner": "t#0"}})
        detail = saved["t"]["details"][0]
        self.assertEqual(detail["houseShopfronts"], bind)
        moved = placement.house_pose(detail, np.c_[np.eye(3), [5, 0, 9]])
        self.assertEqual(moved["houseShopfronts"]["matrices"][0][12:15], [5, 0, 9])
        self.assertNotIn("houseShopfronts", housewindowbank.listed(saved, {})["t"]["details"][0])


class ShopfrontSaveTest(Base):
    def test_shop_only_save_transfers_mesh_material_lit_glass_and_paint(self):
        from app import trackedits, trackhouses, trackview

        _, v, faces = wall()
        mesh = kn5.Node(2, "nocol_bld_shp_00_1", 1, visible=1, renderable=1, material=0,
                        vertices=v, indices=faces.ravel(), bs_center=(6., 2., 0.), bs_radius=7.)
        tree = kn5.Node(1, "map2lap", 1, matrix=IDENTITY, children=[mesh])
        kn5.write(self.kn5, [], [material("shp_00_1")], tree)
        objects = {"t": {"kinds": ["house"], "parents": [-1], "at": [[6., 0., 0.]],
                         "faces": [[[0, 0, len(faces)]]], "details": [{}]}}
        objectlist.write(self.kn5, objects)
        edit = {"id": "t#0", "shopfront": "shop_awning", "shopfrontColour": "blue"}
        state = trackedits.load(self.ac, self.name)
        trackedits.save(self.ac, self.name, {**state, "id": "shop", "houses": [edit]})
        delta = trackview.copy_index(self.ac, self.name)
        self.assertIn("shopwall_shp_00_1", [mat["name"] for mat in delta["materials"]])
        self.copy("fitted")
        path = self.own("fitted")
        baked = kn5.scan(path)
        owners = trackview.list_of(path)
        entry = owners["t"]
        index = entry["faces"][0][0][0]
        self.assertEqual(baked["materials"][baked["meshes"][index]["material"]].name, "shopwall_shp_00_1")
        bind = entry["details"][0]["houseShopfronts"]
        self.assertEqual(bind["lit"].count(True), 1)
        self.assertEqual(bind["colour"], "blue")
        self.assertEqual(len(bind["matrices"]), 4)
        exported = next(iter(housewindowbank.race_index(Path(path).parent)["house_windows"].values()))
        self.assertEqual(exported["model"], "shop_awning")
        self.assertEqual(exported["lit"], bind["lit"])
        restored, listing = trackhouses.extend(path, baked, owners, [{"id": "t#0", "shopfront": "painted"}])
        self.assertFalse(restored["house_windows"])
        index = listing["t"]["faces"][0][0][0]
        self.assertEqual(restored["materials"][restored["meshes"][index]["material"]].name, "shp_00_1")


if __name__ == "__main__":
    unittest.main()
