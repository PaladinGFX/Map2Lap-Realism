"""The house editor replaces only its selected sign and retains its mounting face."""
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import generator
import exitsigns
from app import houseboards, trackhouses
from track import kn5


class BuildingSignTest(unittest.TestCase):
    def test_recovers_old_building_name_and_spaces_from_rounded_atlas_uvs(self):
        glyphs = exitsigns.lettering()["glyphs"]
        text = "Hôtel Untere Hütte"
        pos, uv, faces = [], [], []
        x = 1383.
        for ch in text:
            g = glyphs[ch]
            l, t, r, b = np.array(g["bbox"]) * .008
            if r > l and b > t:
                u, v, s, w = g["uv"]
                a = len(pos)
                pos.extend([(x+l, 930-b, 100.), (x+r, 930-b, 100.), (x+r, 930-t, 100.), (x+l, 930-t, 100.)])
                uv.extend([(u,-v),(s,-v),(s,-w),(u,-w)])
                faces.extend([(a,a+1,a+2),(a,a+2,a+3)])
            x += g["advance"] * .008
        vertices = np.zeros(len(pos), kn5.VERTEX)
        vertices["pos"], vertices["uv"], vertices["normal"] = np.round(pos,3), np.round(uv,4), [0,0,1]
        self.assertEqual(houseboards.read_letters([(vertices,np.asarray(faces)[::-1])], [0,0,1], False), text)

    def test_saved_boards_coexist_and_each_label_can_change_on_its_own(self):
        from test_house_storeys import StoreyTest
        source, listing = StoreyTest().house()
        change = {"id":"t#0", "wallSign":"sign_carved", "wallSignText":"Untere Hütte", "bladeSign":"blade_hotel",
                  "bladeSignText":"HOTEL", "wallSignColour":"forest"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "track.kn5")
            path.touch()
            scan, objects = trackhouses.extend(path, source, listing, [change])
            preview, _ = trackhouses.extend(path, scan, objects, [{"id":"t#0"}], preview=True)
            opts = preview["house_options"]
            self.assertEqual(opts["sourceWallSignText"], "Untere Hütte")
            self.assertEqual(opts["sourceBladeSignText"], "HOTEL")
            renamed, result = trackhouses.extend(path, scan, objects, [{"id":"t#0","wallSignText":"Zur Post"}])
            edit = result["t"]["details"][0]["buildingSigns"]
            self.assertEqual(edit["wallSign"]["text"], "Zur Post")
            self.assertEqual(edit["bladeSign"]["text"], "HOTEL")
            def blade_spans(scene, entries):
                return [span for span in entries["t"]["faces"][0] if scene["materials"][
                    scene["meshes"][span[0]]["material"]].name.startswith("m2l_board_bladeSign_")]
            self.assertTrue(blade_spans(scan, objects))
            self.assertEqual(blade_spans(scan, objects), blade_spans(renamed, result))

if __name__ == "__main__":
    unittest.main()
