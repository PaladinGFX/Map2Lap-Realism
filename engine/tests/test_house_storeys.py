"""Upper facade finishes meet at the retained building's first storey boundary."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import housestoreys
from track import kn5


class StoreyTest(unittest.TestCase):
    def test_floor_plane_follows_eaves_above_a_sloping_foundation(self):
        parameters = {"floors": 3, "floor_h": 2.8, "height": 8.4}
        self.assertAlmostEqual(housestoreys.upper_start(parameters, 126.4), 120.8)
        self.assertIsNone(housestoreys.upper_start({"floors": 1, "floor_h": 4.}, 126.4))
        self.assertIsNone(housestoreys.upper_start({}, 126.4))
        self.assertIsNone(housestoreys.upper_start(parameters, None))

    def house(self):
        from track import obj_to_kn5

        def mesh(points, uv, faces, slot, visible=True):
            node = obj_to_kn5.mesh_nodes("wall", slot, False, np.array(points, float), np.array(uv, float), np.array(faces))[0]
            return {"name": "nocol_bld" if visible else "1WALL_bldcol", "material": slot, "renderable": visible,
                    "data": (node.vertices, node.indices.reshape(-1, 3))}

        wall = mesh([(0, 0, 0), (12, 0, 0), (12, 6, 0), (0, 6, 0)],
                    [(0, .5), (1, .5), (1, .75), (0, .75)], [[0, 1, 2], [0, 2, 3]], 0)
        lid = [(0, 6, 0), (12, 6, 0), (12, 6, 5)]
        meshes = [wall, mesh(lid, [(0, 0)] * 3, [[0, 1, 2]], 1), mesh(lid, [(0, 0)] * 3, [[0, 1, 2]], 2, False)]
        source = {"meshes": meshes, "materials": [kn5.Material(m, "ksPerPixel", 0, 0, 0, [], [])
                                                  for m in ("fac_00_1", "rsl_00_1", "pnl_00_1")]}
        details = {"footprint": [[0, 0], [12, 0], [12, 5], [0, 5]],
                   "parameters": {"roof": "flat", "floors": 2, "height": 6., "floor_h": 3.}}
        listing = {"t": {"kinds": ["house"], "parents": [-1], "at": [[6., 0., 2.5]],
                         "faces": [[[0, 0, 2], [1, 0, 1], [2, 0, 1]]], "details": [details]}}
        return source, listing

    def test_two_storey_wood_and_stucco_remain_editable_after_transfer(self):
        import tempfile
        from app import trackhouses

        source, listing = self.house()
        edit = {"id": "t#0", "facadeUpper": "larch_vertical", "windowDensity": 50}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "track.kn5")
            path.touch()
            painted, listing = trackhouses.extend(path, source, listing, [edit])
            slots = [painted["materials"][painted["meshes"][i]["material"]] for i, _, _ in listing["t"]["faces"][0]]
            self.assertTrue(any(mat.shader == "ksPerPixelMultiMap" for mat in slots))
            for i, _, _ in listing["t"]["faces"][0]:
                item = painted["meshes"][i]
                if painted["materials"][item["material"]].shader == "ksPerPixelMultiMap":
                    self.assertGreaterEqual(item["data"][0]["pos"][:, 1].min(), 3.)
            saved = listing["t"]["details"][0]
            self.assertEqual(saved["windowDensity"], 50)
            restored, listing = trackhouses.extend(path, painted, listing, [{"id": "t#0", "windowDensity": 100}])
            self.assertEqual(listing["t"]["details"][0].get("windowDensity", 100), 100)
            from app import housefacades
            self.assertFalse(any(housefacades.is_relocated(restored["materials"][restored["meshes"][i]["material"]])
                                 for i, _, _ in listing["t"]["faces"][0]))

    def test_basement_with_original_facade_and_fewer_windows_per_row(self):
        import tempfile
        from app import trackhouses

        source, listing = self.house()
        edit = {"id": "t#0", "basement": True}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "track.kn5")
            path.touch()
            full, _ = trackhouses.extend(path, source, listing, [edit], preview=True)
            edit["windowDensity"] = 50
            preview, objects = trackhouses.extend(path, source, listing, [edit], preview=True)
            self.assertGreater(len(preview["house_picks"]), 0)
            self.assertLess(len(preview["house_picks"]), len(full["house_picks"]))
            self.assertTrue(objects["t"]["details"][0]["basement"])
            self.assertEqual(objects["t"]["details"][0]["windowDensity"], 50)

    def test_house_structure_changes_roof_collision_lid_and_separate_finishes(self):
        import tempfile
        from app import trackhouses
        source, listing = self.house()
        edit = {"id": "t#0", "basement": True, "addedFloors": 1, "facadePlinth": "brickwork",
                "plinthHeight": .6, "facadeBasement": "rubble_stone", "facadeUpper": "larch_vertical"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "track.kn5")
            path.touch()
            out, objects = trackhouses.extend(path, source, listing, [edit], preview=True)
            saved = objects["t"]["details"][0]
            self.assertTrue(saved["basement"])
            self.assertEqual(saved["parameters"]["floors"], 3)
            self.assertEqual(listing["t"]["details"][0]["parameters"]["floors"], 2)
            bounds = {}
            with path.open("rb") as f:
                for _, (i, _, _), v, _ in trackhouses._pieces(f, out, objects["t"], [0]):
                    mat = out["materials"][out["meshes"][i]["material"]]
                    bounds.setdefault(mat.name, []).extend(v["pos"][:, 1])
            for material, low, high in (("rubble_stone", -3, 0), ("brickwork", 0, .6), ("larch_vertical", 3, 9)):
                y = next(y for name, y in bounds.items() if material in name)
                np.testing.assert_allclose([min(y), max(y)], [low, high], atol=1e-5)
            self.assertEqual(max(bounds["pnl_00_1"]), 9)
            self.assertEqual(max(bounds["rsl_00_1"]), 9)
            self.assertEqual(out["house_options"]["sourceFloors"], 2)
            self.assertIn("brickwork", out["house_options"]["blenderFacades"])

    def test_floor_and_basement_repeat_the_wall_at_its_measured_height(self):
        v = np.zeros(8, kn5.VERTEX)
        v["pos"] = [(x, y, 0) for y in (-7., 0., 3., 6.) for x in (0., 4.)]
        v["uv"] = v["pos"][:, :2] * [.2, -.25]
        tri = np.array([(j, j+1, j+2) for j in range(6)], dtype="<u2")
        bands = list(housestoreys.wall_extension(v, tri, ground=0., eave=6., height=3., extra=1, basement=True))
        bounds = [(float(w["pos"][faces, 1].min()), float(w["pos"][faces, 1].max())) for w, faces in bands]
        self.assertIn((6., 9.), bounds)
        self.assertIn((-3., 0.), bounds)
        self.assertIn((-7., -3.), bounds)
        self.assertFalse(any(a < -3. and b > -3. for a, b in bounds))
        top = next((w, t) for w, t in bands if w["pos"][t, 1].min() == 6.)
        np.testing.assert_allclose(top[0]["uv"][:, 1], (top[0]["pos"][:, 1] - 3.) * -.25)

    def test_house_density_validation(self):
        from app import trackhouses
        for bad in (-1, 101, "75", True, None, float("nan")):
            self.assertIsNotNone(trackhouses.problems([{"id": "t#0", "windowDensity": bad}]))
        for density in (0, 50, 100):
            self.assertIsNone(trackhouses.problems([{"id": "t#0", "windowDensity": density}]))

    def test_sloping_quads_split_with_matching_uvs_winding_and_normals(self):
        vertices = np.zeros(4, kn5.VERTEX)
        vertices["pos"] = [(0, -2, 0), (4, 0, 0), (4, 8, 0), (0, 8, 0)]
        vertices["normal"] = [0, 0, 1]
        vertices["tangent"] = [1, 0, 0]
        vertices["uv"] = vertices["pos"][:, :2] * [.2, -.25]
        faces = np.array([[0, 1, 2], [0, 2, 3]], dtype="<u2")
        pieces = housestoreys.split(vertices, faces, 3.)
        self.assertEqual([upper for upper, _, _ in pieces], [False, True])
        total, edges = [], []
        for upper, v, tri in pieces:
            p = v["pos"][tri]
            self.assertTrue(np.all(p[:, :, 1] >= 3.) if upper else np.all(p[:, :, 1] <= 3.))
            areas = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])[:, 2] / 2
            self.assertTrue(np.all(areas > 0.))
            total.append(areas.sum())
            np.testing.assert_allclose(v["uv"], v["pos"][:, :2] * [.2, -.25])
            np.testing.assert_allclose(v["normal"], np.tile([0, 0, 1], (len(v), 1)))
            np.testing.assert_allclose(v["tangent"], np.tile([1, 0, 0], (len(v), 1)))
            edges.append(sorted(v["pos"][v["pos"][:, 1] == 3., 0].tolist()))
        self.assertEqual(edges[0], edges[1])
        np.testing.assert_allclose(total, [16., 20.])

    def test_touching_plane_has_no_duplicate_or_zero_area_faces(self):
        vertices = np.zeros(7, kn5.VERTEX)
        vertices["pos"] = [(0, 0, 0), (2, 2, 0), (0, 4, 0), (2, 0, 0),
                           (0, 2, 0), (2, 4, 0), (0, 2, 1)]
        faces = np.array([[0, 1, 2], [0, 3, 1], [1, 5, 2], [1, 4, 6]], dtype="<u2")
        parts = housestoreys.split(vertices, faces, 2.)
        self.assertEqual([len(tri) for _, _, tri in parts], [2, 3])
        for _, v, tri in parts:
            p = v["pos"][tri]
            self.assertTrue(np.all(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) > 0))
            self.assertEqual(tri.dtype, np.uint16)


if __name__ == "__main__":
    unittest.main()
