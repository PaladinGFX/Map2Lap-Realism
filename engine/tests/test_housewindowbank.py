"""Saved house windows share native geometry across frames and move with their owning house."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
from app import builtinobjects, housewindowbank as bank, placement, parkedmodels, trackcopy, trackview, objectlibrary, trackedits, trackmodels
from track import kn5, objectlist
from test_trackcopy import Base


def pose(x=0.):
    """Scaled window in AC's column-major representation. Pure."""
    return [2, 0, 0, 0, 0, 3, 0, 0, 0, 0, .2, 0, x, 4, 0, 1]


def window_glb(model, colour):
    """A frame and pane with independent material factors. Pure."""
    parts = []
    for name in ("frame", "glass"):
        red = .5 if colour and name == "frame" else .1
        parts.append((np.array([[0., 0, 0], [1., 0, 0], [0., 1, 0]]), np.zeros((3, 2)), [[0, 1, 2]],
                      {"name": name, "pbrMetallicRoughness": {"baseColorFactor": [red, .25, .75, 1.]}}))
    return builtinobjects._glb(parts, Image.new("RGB", (4, 4)))


class WindowBankTest(unittest.TestCase):
    def test_many_windows_and_two_paints_share_the_same_geometry(self):
        bindings = {"tile#0": {"model": "alpine", "colour": "", "matrices": [pose(2), pose(4)]},
                    "tile#1": {"model": "alpine", "colour": "pine", "matrices": [pose(6), pose(8)]}}
        with tempfile.TemporaryDirectory() as root, patch.object(bank.housewindows, "glb", window_glb):
            track = Path(root)
            bank.export(track, bindings)
            native = kn5.read(track / bank.FOLDER / "models.kn5")
            self.assertEqual(len(native["root"].children), 2)
            script = (track / "extension" / bank.SCRIPT).read_text()
            rows = parkedmodels.placement_rows(script, columns=(15,))
            self.assertEqual([row[0] for row in rows], ["0"] * 4)
            self.assertEqual([float(row[10]) for row in rows], [2, 4, 6, 8])
            self.assertEqual([int(row[13]) for row in rows], [0, 0, 1, 1])
            self.assertEqual(len(list((track / bank.FOLDER).glob("paint-*.dds"))), 1)
            variants = list(bank.race_index(track)["house_windows"].values())
            self.assertEqual(len(variants), 2)
            self.assertEqual(variants[0]["matrices"] + variants[1]["matrices"], [pose(2), pose(4), pose(6), pose(8)])
            self.assertEqual(variants[1]["colour"], "pine")
            bank.export(track, {})
            self.assertFalse((track / bank.FOLDER / "models.kn5").exists())
            self.assertNotIn(bank.SCRIPT, (track / "extension/ext_config.ini").read_text())

    def test_shutter_states_share_geometry_and_only_lit_glass_follows_night(self):
        item = {"model": "alpine", "colour": "pine", "variants": ["alpine", "alpine_half", "alpine", "alpine_closed"],
                "lit": [True, True, False, False], "matrices": [pose(x) for x in range(4)]}
        with tempfile.TemporaryDirectory() as root, patch.object(bank.housewindows, "glb", window_glb):
            track = Path(root)
            bank.export(track, {"tile#0": item})
            native = kn5.read(track / bank.FOLDER / "models.kn5")
            self.assertEqual(len(native["root"].children), 6)
            script = (track / "extension" / bank.SCRIPT).read_text()
            self.assertIn("ac.TrackCondition('NIGHT_SMOOTH')", script)
            self.assertIn('ksEmissive', script)
            self.assertIn("[INCLUDE: common/materials_track.ini]", script)
            self.assertIn("[Material_RoomWindows]", script)
            self.assertIn("Meshes = nocol_m2lwindow_?_glass_?", script)
            self.assertIn("EmissiveMode = DIFFUSE_TEXTURE", script)
            self.assertIn("EmissiveDiffuseEXP = 1", script)
            self.assertIn("applyShaderReplacements(paneShader, ac.IncludeType.Track)", script)
            self.assertIn("glass:setDepthMode(render.DepthMode.LessEqual)", script.split("if v[15] == 1 then")[1])
            rows = bank.race_index(track)["house_windows"].values()
            actual = sorted((m[12], shape, lit) for row in rows
                            for m, shape, lit in zip(row["matrices"], row["variants"], row["lit"]))
            self.assertEqual(actual, list(zip(range(4), item["variants"], item["lit"])))

    def test_alpine_paint_pairs_cover_only_shutters_and_survive_spectator_transfer(self):
        bindings = {"tile#0": {"model": "alpine", "colour": "pine", "variants": list(bank.housewindows.SHUTTERS),
                               "matrices": [pose(x) for x in range(3)]},
                    "tile#1": {"model": "casement", "colour": "pine", "matrices": [pose(5)]},
                    "tile#2": {"model": "alpine", "colour": "", "matrices": [pose(6)]}}
        with tempfile.TemporaryDirectory() as root:
            track = Path(root)
            bank.export(track, bindings)
            folder = track / bank.FOLDER
            shutter_files = list(folder.glob("shutter-*.dds"))
            self.assertEqual(len(shutter_files), 1)
            expected = bank.housewindows.SHUTTER_COLOURS["pine"]
            with Image.open(shutter_files[0]) as image:
                # The native BC1 solid-colour block quantises channels to RGB565.
                np.testing.assert_allclose(image.convert("RGB").getpixel((0, 0)), list(bytes.fromhex(expected[1:])), atol=7)
            catalogue = json.loads((folder / "styles.json").read_bytes())
            self.assertEqual(catalogue["shutterPaints"], {"pine": expected})
            nodes = kn5.read(folder / "models.kn5")["root"].children
            for i, style in enumerate(catalogue["styles"]):
                has_shutter_mesh = any(node.name.startswith(f"nocol_m2lwindow_{i}_shutter_") for node in nodes)
                self.assertEqual(has_shutter_mesh, style in bank.housewindows.SHUTTERS)
            rows = bank.race_index(track)["house_windows"].values()
            for row in rows:
                if row["model"] in bank.housewindows.SHUTTERS and row["colour"]:
                    self.assertEqual(row["shutterColour"], expected)
                else:
                    self.assertNotIn("shutterColour", row)
            # Earlier installed banks paint frames only.
            del catalogue["shutterPaints"]
            (folder / "styles.json").write_text(json.dumps(catalogue))
            self.assertTrue(all("shutterColour" not in row for row in bank.race_index(track)["house_windows"].values()))
            bank.export(track, {"tile#1": bindings["tile#1"]})
            self.assertFalse(any(folder.glob("shutter-*.dds")))

    def test_only_doors_with_painted_trim_export_a_shared_companion_paint(self):
        bindings = {style: {"model": style, "colour": "pine", "matrices": [pose(2), pose(4)]}
                    for style in [*bank.housewindows.DOORS, "alpine"]}
        with tempfile.TemporaryDirectory() as root:
            track = Path(root)
            bank.export(track, bindings)
            folder = track / bank.FOLDER
            trim_files = list(folder.glob("trim-*.dds"))
            self.assertEqual(len(trim_files), 1)
            colour = bank.housewindows.DOOR_TRIM_COLOURS["pine"]
            with Image.open(trim_files[0]) as image:
                # BC1 stores red and blue in five bits each, dropping up to seven sRGB levels.
                np.testing.assert_allclose(image.convert("RGB").getpixel((0, 0)), list(bytes.fromhex(colour[1:])), atol=7)
            catalogue = json.loads((folder / "styles.json").read_bytes())
            self.assertEqual(catalogue["trimPaints"], {"pine": colour})
            nodes = kn5.read(folder / "models.kn5")["root"].children
            for i, style in enumerate(catalogue["styles"]):
                if style in bank.housewindows.TRIMMED_DOORS:
                    self.assertTrue(any(node.name.startswith(f"nocol_m2lwindow_{i}_trim_") for node in nodes))
            for row in bank.race_index(track)["house_windows"].values():
                self.assertEqual(row.get("trimColour"), colour if row["model"] in bank.housewindows.TRIMMED_DOORS else None)
            del catalogue["trimPaints"]
            (folder / "styles.json").write_text(json.dumps(catalogue))
            self.assertTrue(all("trimColour" not in row for row in bank.race_index(track)["house_windows"].values()))
            bank.export(track, {"alpine": bindings["alpine"]})
            self.assertFalse(any(folder.glob("trim-*.dds")))

    def test_placements_copy_and_transfer_follow_the_house_foot(self):
        entry = {"kinds": ["house"], "parents": [-1], "at": [[0, 0, 0]], "faces": [[[0, 0, 2]]],
                 "details": [{"footprint": [[0,0],[1,0],[1,1]], "houseWindows": {"model": "alpine", "colour": "", "matrices": [pose(2)]},
                              "houseDoors": {"model": "panelled", "colour": "", "matrices": [pose(3)]}}]}
        objects = {"tile": entry}
        scan = {"house_windows": {"tile#0": entry["details"][0]["houseWindows"],
                                  "tile#0/door": {**entry["details"][0]["houseDoors"], "owner": "tile#0"}}}
        moved = [{"id": "tile#0", "x": 4., "y": 2., "z": 0., "scale": 2., "turn": 90.}]
        heights = [{"id": "ground", "x": 2, "z": -2, "nx": 3, "nz": 3, "mm": [0,0,0,0,1500,0,0,0,0]}]
        bindings = bank.placed(scan, objects, moved, heights)
        result = np.array(bindings["tile#0"]["matrices"][0]).reshape(4,4).T
        np.testing.assert_allclose(result[:3,3], [4, 11.5, -4])
        np.testing.assert_allclose(result[:3,:3], placement.turning(90) @ np.diag([4.,6.,.4]), atol=1e-12)
        copied = placement.house_pose(entry["details"][0], np.c_[placement.turning(90) * 2, [4, 3.5, 0]])
        np.testing.assert_allclose(np.reshape(copied["houseWindows"]["matrices"][0], (4,4)).T, result, atol=1e-12)
        saved = bank.listed(objects, bindings)
        self.assertEqual(saved["tile"]["details"][0]["houseWindows"], bindings["tile#0"])
        np.testing.assert_allclose(saved["tile"]["details"][0]["houseDoors"]["matrices"][0][12:15], [4, 11.5, -6])
        self.assertNotIn("owner", saved["tile"]["details"][0]["houseDoors"])
        self.assertEqual(copied["houseDoors"]["model"], "panelled")
        cleared = bank.listed(saved, {})
        self.assertNotIn("houseWindows", cleared["tile"]["details"][0])
        self.assertEqual(objects["tile"]["details"][0]["houseWindows"]["matrices"], [pose(2)])


class SaveWindowTest(Base):
    def test_copied_door_without_footprint_carries_its_own_model(self):
        from app import trackcopies
        door = {"model": "panelled", "colour": "red", "matrices": [pose(2)]}
        self.objects["t_0_0"]["details"] = [{}, {}, {}, {}, {}, {"houseDoors": door}]
        matrix = np.c_[np.eye(3), [5, 0, 0]].ravel().tolist()
        clone = {"id": "copy_" + "a" * 24, "parts": [{"source": "t_0_0#5", "parent": -1, "matrix": matrix}]}
        _, objects = trackcopies._generate(self.kn5, kn5.scan(self.kn5), self.objects, [clone])
        inherited = objects[clone["id"]]["details"][0]["houseDoors"]
        self.assertEqual(inherited["matrices"][0][12], 7)
        moved = [{"id": clone["id"] + "#0", "x": 3, "y": 2, "z": 1, "scale": 1., "turn": 0.}]
        placed = placement.list_placed(objects, moved)[clone["id"]]["details"][0]["houseDoors"]
        self.assertEqual(placed["matrices"][0][12:15], [10, 6, 1])

    def test_library_windows_share_the_house_bank_and_retain_optional_collision(self):
        raw = bank.housewindows.glb("alpine", "")
        digest = hashlib.sha256(raw).hexdigest()
        model = bank.modeldata.load(raw)
        meta = {"category": "window", "name": "Alpine", "collision": "none", "schema": objectlibrary.SCHEMA,
                "kind": "model", "anchor": [0., 0., 0.], "metres_per_unit": 1., "native_window": {"style": "alpine"},
                "model": {"sha256": digest, "file": "original/model.glb"}, "geometry": objectlibrary._summary(model)}
        meta["id"] = objectlibrary.identity(digest, meta)
        asset, record = trackmodels.snapshot_description(meta)
        with patch.object(objectlibrary, "_folder", return_value=Path(self.ac)):
            trackmodels._store_snapshot(meta["id"], raw, asset, record)
        detail = {"footprint": [[0, 0], [1, 0], [1, 1]], "houseWindows": {
            "model": "alpine", "colour": "forest", "matrices": [pose(x) for x in range(3)]}}
        self.objects["t_0_0"]["details"] = [{}, {}, {}, detail, {}, {}]
        objectlist.write(self.kn5, self.objects)
        models = [{"id": "instance_" + str(i) * 24, "asset": asset, "at": [x, 0, 0], "collision": mode, "replaces": None}
                  for i, (x, mode) in enumerate([(10, "none"), (15, "mesh"), (20, "none")])]
        now = trackedits.load(self.ac, self.name)
        trackedits.save(self.ac, self.name, {**now, "models": models, "id": "library-windows",
                       "deleted": [{"id": models[2]["id"] + "#0", "position": [20, 0, 0]}]})
        self.copy("manual")
        def verify(name):
            path = Path(self.own(name))
            groups = bank.race_index(path.parent)["house_windows"].values()
            self.assertEqual(sorted(m[12] for g in groups for m in g["matrices"]), [0, 1, 2, 10, 15])
            meshes = kn5.scan(path)["meshes"]
            proxies = [m for m in meshes if "m2l_model" in m["name"]]
            self.assertTrue(proxies)
            self.assertTrue(all(not m["renderable"] and m["name"].startswith("1WALL_") for m in proxies))
            geo = kn5.read(path.parent / bank.FOLDER / "models.kn5")["root"]
            self.assertEqual(sum(m.indices.size // 3 for m in geo.children), meta["geometry"]["triangles"])
        verify("manual")
        for folder in ("out", "cache"):
            shutil.rmtree(Path(self.ac, folder), ignore_errors=True)
        trackcopy.save(self.ac, "manual", copy_to="portable")
        verify("portable")

    def test_save_again_after_transfer_and_delete_the_house(self):
        detail = {"footprint": [[0, 0], [1, 0], [1, 1]], "houseWindows": {
            "model": "alpine", "colour": "forest", "matrices": [pose(x) for x in range(3)],
            "variants": ["alpine", "alpine_half", "alpine_closed"], "lit": [True, False, False]}}
        self.objects["t_0_0"]["details"] = [{}, {}, {}, detail, {}, {}]
        objectlist.write(self.kn5, self.objects)
        self.copy("first")
        for folder in ("out", "cache"):
            shutil.rmtree(Path(self.ac, folder), ignore_errors=True)
        trackcopy.save(self.ac, "first", copy_to="second")
        for name in ("first", "second"):
            folder = Path(self.own(name)).parent
            self.assertTrue((folder / bank.FOLDER / "models.kn5").is_file())
            actual = trackview.list_of(self.own(name))["t_0_0"]["details"][3]
            self.assertEqual(detail["houseWindows"], actual["houseWindows"])
            self.assertNotIn("anchor", actual["houseWindows"])
            self.assertNotIn("frameColour", actual["houseWindows"])
        self.assertEqual((Path(self.own("first")).parent / bank.FOLDER / "models.kn5").read_bytes(),
                         (Path(self.own("second")).parent / bank.FOLDER / "models.kn5").read_bytes())
        self.edits(deleted=["t_0_0#3"])
        self.copy("deleted")
        self.assertFalse((Path(self.own("deleted")).parent / bank.FOLDER / "models.kn5").exists())
        self.assertNotIn("houseWindows", trackview.list_of(self.own("deleted"))["t_0_0"]["details"][3])


if __name__ == "__main__":
    unittest.main()
