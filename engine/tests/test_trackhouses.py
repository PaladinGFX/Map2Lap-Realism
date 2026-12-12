"""Generator roof profiles and facade finishes applied to one Editor house."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import generator
from app import trackhouses


class HouseTest(unittest.TestCase):
    def test_preview_material_shares_normal_image_and_converts_kn5_green_to_gltf(self):
        import io
        from PIL import Image
        from track import kn5
        scan = {"materials": [kn5.Material("stu", "ksPerPixelNM", 0, 0, 0, [],
                   [("txDiffuse", 0, "wall.png"), ("txNormal", 1, "relief.png")])], "wall_images": {}}
        for name, rgb in (("wall.png", (200, 201, 202)), ("relief.png", (60, 85, 235))):
            encoded = io.BytesIO()
            Image.new("RGB", (4, 4), rgb).save(encoded, "PNG")
            scan["wall_images"][name] = encoded.getvalue()
        images, cache = [], {}
        first = trackhouses._preview_material(None, scan, 0, images, cache)
        second = trackhouses._preview_material(None, scan, 0, images, cache)
        self.assertEqual(len(images), 2)
        self.assertEqual(images[first["normalTexture"]["index"]].getpixel((0, 0)), (60, 170, 235))
        self.assertEqual(first["normalTexture"], second["normalTexture"])
        self.assertEqual(images[first["pbrMetallicRoughness"]["baseColorTexture"]["index"]].getpixel((0, 0)),
                         (200, 201, 202))

    def test_shopfront_and_two_independent_sign_selections(self):
        edit = {"id": "t#0", "shopfront": "shop_alpine", "shopfrontColour": "pine",
                "wallSign": "sign_carved", "wallSignText": "Untere Wegscheiderbude", "wallSignColour": "walnut",
                "bladeSign": "blade_hotel", "bladeSignText": "HOTEL", "bladeSignColour": "forest"}
        self.assertIsNone(trackhouses.problems([edit]))
        for invalid in ({"shopfront": "blade_hotel"}, {"wallSign": "blade_inn"}, {"bladeSignText": "a\nb"},
                        {"wallSignText": "x" * 1000}, {"shopfrontColour": "forest"}, {"wallSignText": None}):
            self.assertIsNotNone(trackhouses.problems([{"id": "t#0", **invalid}]))

    def test_multimap_preview_takes_shared_detail_and_linear_paint(self):
        import io
        from PIL import Image
        from track import kn5
        maps = [("txDiffuse", 0, "paint.png"), ("txNormal", 1, "surface_n.png"),
                ("txMaps", 2, "matte.png"), ("txDetail", 3, "surface.png")]
        colours = [[1., .5, .5], [.5, 1., 1.]]
        mats = [kn5.Material("surface", "ksPerPixelMultiMap", 0, 0, 0,
                            [("m2lFacadeTint", 0., (0., 0.), colour, (0., 0., 0., 0.))], maps) for colour in colours]
        scan = {"materials": mats, "wall_images": {}}
        for filename, pixel in (("surface.png", (211, 201, 202)), ("surface_n.png", (45, 59, 190))):
            encoded = io.BytesIO()
            Image.new("RGB", (4, 4), pixel).save(encoded, "PNG")
            scan["wall_images"][filename] = encoded.getvalue()
        images, cache = [], {}
        for slot, colour in enumerate(colours):
            mat = trackhouses._preview_material(None, scan, slot, images, cache)
            self.assertEqual(mat["pbrMetallicRoughness"]["baseColorFactor"], [*colour, 1.])
            self.assertEqual(images[mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]].getpixel((0, 0)),
                             (211, 201, 202))
            self.assertIn("normalTexture", mat)
        self.assertEqual(len(images), 2)

    def test_attic_floor_closes_a_recess_beneath_an_edited_roof(self):
        # A six-sided house with one recessed corner, like the Heiligenblut house.
        ring = np.array([[0., 0.], [12., 0.], [12., 5.], [9., 5.], [9., 8.], [0., 8.]])
        for shape in trackhouses.OPTIONS["roof"]:
            with self.subTest(shape=shape):
                parts = trackhouses.roof_mesh(ring, 8., {"roof": "flat", "pitch": 24}, shape)
                faces = np.concatenate([v["pos"][tri] for _, v, tri in parts])
                # The radial roof's apron has a level soffit below its top surface.
                level = 8. - trackhouses.buildings.mesh.ROOF_EDGE_DEPTH_M if shape in ("dome", "onion", "spherical") else 8.
                inside = ((faces[:, :, 0] >= 0) & (faces[:, :, 0] <= 12) &
                          (faces[:, :, 2] >= -8) & (faces[:, :, 2] <= 0)).all(axis=1)
                horizontal = faces[inside & np.isclose(faces[:, :, 1], level).all(axis=1)]
                normals = np.cross(horizontal[:, 1] - horizontal[:, 0], horizontal[:, 2] - horizontal[:, 0])
                if shape == "flat":
                    self.assertAlmostEqual(normals[:, 1].sum() / 2, 12 * 8 - 3 * 3)
                else:
                    floor = horizontal[normals[:, 1] < 0]
                    self.assertAlmostEqual(-normals[normals[:, 1] < 0, 1].sum() / 2, 12 * 8)
                    self.assertEqual(set(map(tuple, floor.reshape(-1, 3)[:, [0, 2]])),
                                     {(0, 0), (12, 0), (12, -8), (0, -8)})

    def test_pitched_roofs_rise_above_the_same_eave(self):
        ring = np.array([[-5., -4.], [5., -4.], [5., 4.], [-5., 4.]])
        params = dict(roof="flat", roof_height=0., pitch=25)
        for shape in ("gabled", "hipped", "skillion", "pyramidal"):
            parts = trackhouses.roof_mesh(ring, 8., params, shape)
            positions = np.concatenate([p["pos"] for _, p, _ in parts])
            self.assertGreater(positions[:, 1].max(), 9., shape)
        flat = trackhouses.roof_mesh(ring, 8., params, "flat")
        np.testing.assert_allclose(flat[0][1]["pos"][:, 1], 8.)

    def test_replacing_roof_keeps_a_lower_porch_and_neighbour_in_the_same_mesh(self):
        from track import kn5, obj_to_kn5
        from pathlib import Path
        from tempfile import TemporaryDirectory
        ring = [[0., 0.], [8., 0.], [8., -6.], [0., -6.]]
        triangle = np.array([[0., 7., 0.], [8., 7., 0.], [4., 9., -3.]])
        roofs = np.vstack([triangle, triangle - [0., 5., 0.], triangle + [12., 0., 0.]])
        def mesh(p, triangles, slot, shown):
            node = obj_to_kn5.mesh_nodes("roof", slot, False, p, np.zeros((len(p), 2)), triangles)[0]
            return {"name": "nocol_bld" if shown else "1WALL_bldcol", "material": slot, "renderable": shown,
                    "data": (node.vertices, node.indices.reshape(-1, 3))}
        meshes = [mesh(roofs, np.arange(9).reshape(3, 3), 0, True), mesh(triangle * [1, 0, 1] + [0, 7., 0],
                                                                          np.array([[0, 1, 2]]), 1, False)]
        scan = {"meshes": meshes, "materials": [kn5.Material(m, "ksPerPixel", 0, 0, 0, [], []) for m in ("rsl_00_1", "pnl_00_1")]}
        listing = {"tile": {"kinds": ["house", "house"], "parents": [-1, -1],
                            "faces": [[[0, 0, 2], [1, 0, 1]], [[0, 2, 1]]],
                            "details": [{"footprint": ring, "parameters": {"roof": "gabled"}}, {}]}}
        with TemporaryDirectory() as folder:
            path = Path(folder, "track.kn5")
            path.touch()
            out, objects = trackhouses.extend(path, scan, listing, [{"id": "tile#0", "roof": "flat"}])
        self.assertEqual(listing["tile"]["faces"][1], objects["tile"]["faces"][1])
        self.assertIn([1, 0, 1], objects["tile"]["faces"][0])
        self.assertNotIn([1, 0, 1], out["wall_hidden"])
        points = np.vstack([m["data"][0]["pos"] for m in out["meshes"][2:]])
        self.assertEqual(set(points[:, 1]), {2., 4., 7.})
        self.assertEqual(listing["tile"]["faces"][0], [[0, 0, 2], [1, 0, 1]])

    def test_copy_carries_the_footprint_and_roof_bearing_to_the_new_house(self):
        from app import placement
        ring = [[0., 0.], [8., 0.], [8., -6.], [0., -6.]]
        details = {"footprint": ring, "parameters": {"roof_direction": 90., "roof_height": 2.}}
        matrix = np.c_[placement.turning(90) * 2, [100., 0., 120.]]
        moved = placement.house_pose(details, matrix)
        self.assertEqual(moved["parameters"]["roof_direction"], 0.)
        self.assertEqual(moved["parameters"]["roof_height"], 4.)
        np.testing.assert_allclose(moved["footprint"], [[100, 120], [100, 104], [88, 104], [88, 120]])
        self.assertEqual(details["footprint"], ring)

    def test_arch_shapes_reveal_the_actual_wall_behind_standalone_rectangular_panels(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from track import kn5

        def panel(material, width, left, uvbox):
            vertices = np.zeros(4, kn5.VERTEX)
            vertices["pos"] = [(left, 0, 0), (left + width, 0, 0), (left + width, 2, 0), (left, 2, 0)]
            u0, v0, u1, v1 = uvbox
            vertices["uv"] = [(u0, v1), (u1, v1), (u1, v0), (u0, v0)]
            return {"name": "nocol_bld", "material": material, "renderable": True,
                    "data": (vertices, np.array([[0, 1, 2], [0, 2, 3]], dtype="<u2"))}

        full_bay = (0, -.75, .25, -.5)
        pane = (53 / 1024, 274 / 1024 - 1, 154 / 1024, 467 / 1024 - 1)
        meshes = [panel(0, 5, 0, full_bay), panel(0, 1, -3, pane), panel(1, 1, 10, full_bay),
                  panel(2, 1, 14, (.52, -.98, .98, -.52)), panel(2, 3, 18, (.02, -.48, .48, -.02))]
        materials = [kn5.Material(m, "ksPerPixel", 0, 0, 0, [], []) for m in ("fac_00_1", "props", "ent_01_0")]
        entry = {"kinds": ["house", "door"], "parents": [-1, 0],
                 "faces": [[[0, 0, 2], [1, 0, 2], [3, 0, 2], [4, 0, 2]], [[2, 0, 2]]]}
        scan = {"materials": materials, "meshes": meshes}
        with TemporaryDirectory() as folder:
            path = Path(folder, "track.kn5")
            path.touch()
            arches, objects = trackhouses.extend(path, scan, {"t": entry},
                                                 [{"id": "t#0", "windows": "arched", "door": "arched_entry"}])
            rows = {}
            with path.open("rb") as f:
                for _, (i, _, _), v, _ in trackhouses._pieces(f, arches, objects["t"], [0, 1]):
                    slot = arches["meshes"][i]["material"]
                    rows[int(v["pos"][:, 0].min())] = arches["materials"][slot].alpha_tested
                    if rows[int(v["pos"][:, 0].min())]:
                        self.assertEqual(trackhouses._image(f, arches, slot).getchannel("A").getextrema(), (0, 0))
            self.assertEqual(rows, {0: False, -3: True, 10: True, 14: True, 18: False})
            self.assertIsNotNone(arches["house_windows"]["t#1/door"]["anchor"])
            painted, again = trackhouses.extend(path, arches, objects, [{"id": "t#0", "windows": "cross", "door": "wood"}])
            with path.open("rb") as f:
                for _, (i, _, _), _, _ in trackhouses._pieces(f, painted, again["t"], [0, 1]):
                    self.assertFalse(painted["materials"][painted["meshes"][i]["material"]].alpha_tested)

    def test_roof_and_facade_colours_use_generator_palettes_and_keep_glass(self):
        from PIL import Image
        from scenery import facades
        source = facades.sheet(Image.new("RGB", (1024, 1024), "white"), (1, 1, 1), False)
        result = trackhouses.sheet(source, "", "", colour="rose")
        self.assertEqual(source.getpixel((104, 370)), result.getpixel((104, 370)))
        r, g, b = result.getpixel((4, 12))
        self.assertGreater(r, g)
        red = np.asarray(trackhouses.roof_texture("rsl", "terracotta"))
        grey = np.asarray(trackhouses.roof_texture("rsl", "anthracite"))
        self.assertGreater(red[:,:,0].mean(), grey[:,:,0].mean())
        self.assertGreater(np.std(grey[:,:,0]), 0)

    def test_facade_and_window_are_independent(self):
        from PIL import Image
        from scenery import facades
        source = facades.sheet(Image.new("RGB", (1024, 1024), "white"), (1, 1, 1), False)
        facade = trackhouses.sheet(source, "clay", "")
        windows = trackhouses.sheet(source, "", "glazed")
        self.assertEqual(source.getpixel((104, 370)), facade.getpixel((104, 370)))
        self.assertNotEqual(source.getpixel((4, 12)), facade.getpixel((4, 12)))
        self.assertEqual(source.getpixel((4, 12)), windows.getpixel((4, 12)))
        self.assertNotEqual(source.getpixel((104, 370)), windows.getpixel((104, 370)))


if __name__ == "__main__":
    unittest.main()
