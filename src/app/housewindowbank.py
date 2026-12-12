"""Portable house-window instances: the saved house owns its transforms, CSP shares one mesh per style."""
from collections import defaultdict
import json
from pathlib import Path

import numpy as np

from app import housewindows, modeldata, modelmesh, parkedmodels, placement, trackheights, trackmodels
from scenery import facades
from track import kn5, obj_to_kn5, textures

FOLDER = Path("extension/map2lap_windows")
SCRIPT = "map2lap_windows.lua"
CONFIG = f"\n; Map2Lap house windows\n[SCRIPT_...]\nSCRIPT = {SCRIPT}\n"

# CSP pools KN5 vertex buffers. Each coloured role shares its material across matching instances.
PANE_SHADER = "[INCLUDE: common/materials_track.ini]\n" + facades.room_window_config("Meshes = nocol_m2lwindow_?_glass_?")
LOADER = f"\nlocal paneShader = [=[{PANE_SHADER}]=]\n" + """
local holders, models, paints, lit = {}, {}, {}, {}
local night, last = ac.TrackCondition('NIGHT_SMOOTH'), -1
local function loadWindows()
  local root = ac.findNodes('luaRoot:yes')
  local folder = ac.getFolder(ac.FolderID.ContentTracks) .. '/' .. ac.getTrackID() .. '/extension/map2lap_windows/'
  local function paint(holder, prefix, role, number, file)
    local meshes = holder:findMeshes(prefix .. role .. '_?')
    local key = prefix .. role .. number
    if paints[key] then
      meshes:setMaterialsFrom(paints[key])
    else
      meshes:ensureUniqueMaterials():setMaterialTexture('txDiffuse', folder .. file .. number .. '.dds')
      paints[key] = meshes
    end
  end
  for row in placements:gmatch('[^\\n]+') do
    local v = {}
    for value in row:gmatch('%S+') do v[#v+1] = tonumber(value) end
    local i = #holders+1
    local holder = root:createNode('M2L_WINDOW_' .. i, false)
    local m = holder:getTransformationRaw()
    m.side:set(v[2], v[3], v[4])
    m.up:set(v[5], v[6], v[7])
    m.look:set(v[8], v[9], v[10])
    m.position:set(v[11], v[12], v[13])
    local prefix = 'nocol_m2lwindow_' .. v[1] .. '_'
    holders[i] = holder
    models[i] = holder:loadKN5({filename='map2lap_windows/models.kn5', filter=prefix .. '?'})
    if not models[i] then error('Could not load house window ' .. v[1]) end
    if v[14] > 0 then
      paint(holder, prefix, 'frame', v[14], 'paint-')
      local accent = accentRoles[v[1]]
      if accent then paint(holder, prefix, accent, v[14], accent .. '-') end
    end
    if v[15] == 1 then
      local glass = holder:findMeshes(prefix .. 'glass_?')
      if lit[v[1]] then
        glass:setMaterialsFrom(lit[v[1]])
      else
        lit[v[1]] = glass:ensureUniqueMaterials()
        lit[v[1]]:applyShaderReplacements(paneShader, ac.IncludeType.Track)
      end
      -- At a distance the pane and its wall can round to the same depth sample.
      glass:setDepthMode(render.DepthMode.LessEqual)
    end
  end
  placements = nil
end

function script.update(dt)
  if placements then loadWindows() end
  local level = night:get()
  if level == last then return end
  last = level
  local glow = rgb(14 * level, 10 * level, 5 * level)
  for _, panes in pairs(lit) do panes:setMaterialProperty('ksEmissive', glow) end
end
"""


def placed(scan, objects, placements, heights):
    """Resolve each window matrix with its house's translation, rotation, scale and ground lift. Pure."""
    windows = scan.get("house_windows", {})
    if not windows or not (placements or heights):
        return windows
    field = trackheights.Field(heights) if heights else None
    by_id = {p["id"]: p for p in placements}
    result = {}
    for owner, binding in windows.items():
        tile, number = binding.get("owner", owner).rsplit("#", 1)
        entry, k = objects[tile], int(number)
        matrix = placement.affine(placement.chain(entry, tile, k, by_id))
        if field:
            # Listed buildings and their children move rigidly with the ground at their placed root's foot.
            root = k
            while entry["parents"][root] >= 0:
                root = entry["parents"][root]
            root_pose = placement.affine(placement.chain(entry, tile, root, by_id)) if root != k else matrix
            x, _, z = root_pose @ [*entry["at"][root], 1]
            matrix[1, 3] += field.at(np.array([x]), np.array([z]))[0][0]
        result[owner] = placement.window_pose(binding, matrix)
    return result


def bindings(objects):
    """Recover the independent opening styles and world poses stored with each owner. Pure."""
    result = {}
    for tile, entry in objects.items():
        for k, detail in enumerate(entry.get("details", ())):
            owner = f"{tile}#{k}"
            for field, suffix in placement.HOUSE_OPENINGS.items():
                if row := detail.get(field):
                    result[owner + suffix] = {**row, "owner": owner} if suffix else dict(row)
    return result


def listed(objects, bindings):
    """Bake the visible window bindings into their owners, dropping a removed or reverted finish. Pure."""
    out = dict(objects)
    for tile, entry in objects.items():
        details = entry.get("details")
        if not details:
            continue
        changed = None
        for k, detail in enumerate(details):
            owner = f"{tile}#{k}"
            for field, suffix in placement.HOUSE_OPENINGS.items():
                binding = bindings.get(owner + suffix)
                if not binding and field not in detail:
                    continue
                if changed is None:
                    changed = list(details)
                if changed[k] is detail:
                    changed[k] = dict(detail)
                if binding:
                    changed[k][field] = {key: binding[key] for key in ("model", "colour", "matrices", "variants", "lit")
                                         if key in binding}
                else:
                    changed[k].pop(field, None)
        if changed is not None:
            out[tile] = {**entry, "details": changed}
    return out


def manual(scan, edits, hidden):
    """Visible Library windows and doors in their edited world poses, including inherited ground offsets. Pure."""
    assets = scan.get("model_assets", {})
    sorts = set(edits.get("object_sorts", ()))
    models = [m for m in scan.get("models", ()) if m["id"] + "#0" not in hidden and assets[m["asset"]]["name"] not in sorts
              and (assets[m["asset"]].get("native_window") or assets[m["asset"]].get("native_door"))]
    if not models:
        return {}
    matrices = trackmodels.view_matrices({**scan, "models": models}, edits.get("placed", []), edits.get("heights", []))
    result = {}
    for model in models:
        asset = assets[model["asset"]]
        style = (asset.get("native_window") or asset["native_door"])["style"]
        result[model["id"] + "#0"] = {"model": style, "colour": "", "matrices": [matrices[model["id"]]]}
    return result


def _write_bank(folder, styles):
    """Write used Blender styles in local space, with shared content-addressed textures."""
    root = kn5.Node(1, "window_models", 1, matrix=parkedmodels.IDENTITY)
    materials, images = [], {}
    for index, style in enumerate(styles):
        model = modeldata.load(housewindows.glb(style, ""))
        native, recipes = modelmesh.materials(model, f"window_{style}", trackmodels.light("prop"))
        offset = len(materials)
        for slot, mat in enumerate(model.materials):
            if mat["name"] == "glass":
                native[slot].props.append(("ksEmissive", 0., (0., 0.), (0., 0., 0.), (0., 0., 0., 0.)))
        materials.extend(native)
        for name, recipe in recipes.items():
            if name not in images:
                images[name] = modelmesh.dds(model, recipe)
        groups = defaultdict(list)
        for part in modelmesh.geometry(model, {"metres_per_unit": 1., "anchor": [0., 0., 0.]}):
            groups[part["material"]].append(part)
        for slot, parts in groups.items():
            role = model.materials[slot]["name"]
            vertices = np.concatenate([p["vertices"] for p in parts])
            offsets = np.cumsum([0, *(len(p["vertices"]) for p in parts[:-1])])
            faces = np.concatenate([p["faces"] + n for p, n in zip(parts, offsets)])
            for v, f in modelmesh.pieces(vertices, faces):
                pos = v["pos"]
                centre = (pos.min(0) + pos.max(0)) / 2
                radius = float(np.linalg.norm(pos - centre, axis=1).max())
                # The window is a surface of its parent house and must remain visible at the same distance.
                distance, _ = obj_to_kn5.view("nocol_bld_")
                root.children.append(kn5.Node(2, f"nocol_m2lwindow_{index}_{role}_{len(root.children)}", 1,
                    visible=1, vertices=v, indices=f.ravel(), bs_center=tuple(centre), bs_radius=radius,
                    lod_out=distance + radius, material=offset + slot))
    kn5.write(folder / "models.kn5", images.items(), materials, root)


def _styles(binding):
    """Geometry keys in opening order. Earlier saved bindings have one style for the house. Pure."""
    return binding.get("variants") or [binding["model"]] * len(binding["matrices"])


def _write_paint(path, colour):
    """Write one solid paint texture shared by all shapes using the selected sRGB colour."""
    rgb = bytes.fromhex(colour[1:])
    pixels = np.full((4, 4, 4), (*rgb, 255), np.uint8)
    path.write_bytes(textures.dds_colour(pixels, "OPAQUE"))


def _accent(style):
    """Secondary painted material and its sRGB palette for a Blender opening style. Pure."""
    if style in housewindows.SHUTTERS:
        return "shutter", housewindows.SHUTTER_COLOURS
    if style in housewindows.TRIMMED_DOORS:
        return "trim", housewindows.DOOR_TRIM_COLOURS
    return None, {}


def export(target, bindings):
    """Write one bank per staged track and CSP rows for the final visible window poses."""
    folder = Path(target) / FOLDER
    script, config = folder.parent / SCRIPT, folder.parent / "ext_config.ini"
    if not bindings and not folder.exists() and not script.exists():
        return
    original = config.read_bytes() if config.exists() else b""
    block = CONFIG.encode()
    kept = original.replace(block, b"").replace(block.replace(b"\n", b"\r\n"), b"")
    for pattern in ("paint-*.dds", "shutter-*.dds", "trim-*.dds"):
        for previous in folder.glob(pattern):
            previous.unlink()
    if bindings:
        folder.mkdir(parents=True, exist_ok=True)
        styles = sorted({style for item in bindings.values() for style in _styles(item)})
        style_ids = {name: i for i, name in enumerate(styles)}
        _write_bank(folder, styles)
        accents = {style: _accent(style) for style in styles}
        accent_paints = {"shutter": {}, "trim": {}}
        paints, rows = {}, []
        for item in bindings.values():
            colour, paint = item["colour"], 0
            if colour:
                if colour not in paints:
                    paints[colour] = len(paints) + 1
                    _write_paint(folder / f"paint-{paints[colour]}.dds", housewindows.COLOURS[colour])
                paint = paints[colour]
            lights = item.get("lit") or [False] * len(item["matrices"])
            for style, matrix, lit in zip(_styles(item), item["matrices"], lights, strict=True):
                role, palette = accents[style]
                if paint and role and colour not in accent_paints[role]:
                    accent_paints[role][colour] = palette[colour]
                    _write_paint(folder / f"{role}-{paint}.dds", palette[colour])
                values = np.reshape(matrix, (4, 4))[:, :3].ravel()
                rows.append(f"{style_ids[style]} " + " ".join(format(v, ".12g") for v in values) + f" {paint} {int(lit)}")
        catalogue = {"styles": styles, "paints": ["", *paints]}
        catalogue.update({role + "Paints": values for role, values in accent_paints.items()})
        (folder / "styles.json").write_text(json.dumps(catalogue), encoding="utf-8")
        roles = ", ".join(f"[{style_ids[style]}]='{role}'" for style, (role, _) in accents.items() if role)
        script.write_text("local placements = [[\n" + "\n".join(rows) + f"\n]]\nlocal accentRoles = {{{roles}}}\n"
                          + LOADER, encoding="utf-8")
        kept += block
    else:
        script.unlink(missing_ok=True)
        (folder / "models.kn5").unlink(missing_ok=True)
        (folder / "styles.json").unlink(missing_ok=True)
    if kept != original:
        config.write_bytes(kept)


def race_index(track):
    """Read the installed style and placement rows for the spectator's shared window renderer."""
    folder = track / FOLDER
    script = folder.parent / SCRIPT
    if not script.is_file() or not (folder / "styles.json").is_file() or not (folder / "models.kn5").is_file():
        return {}
    catalogue = json.loads((folder / "styles.json").read_bytes())
    grouped = {}
    for row in parkedmodels.placement_rows(script.read_text(encoding="utf-8"), columns=(15,)) or ():
        style, paint = int(row[0]), int(row[13])
        key = f"windows_{style}_{paint}"
        if key not in grouped:
            model, colour = catalogue["styles"][style], catalogue["paints"][paint]
            grouped[key] = {"model": model, "colour": colour, "matrices": [], "variants": [], "lit": []}
            if paint:
                grouped[key]["frameColour"] = housewindows.COLOURS[colour]
                role, _ = _accent(model)
                if role and colour in catalogue.get(role + "Paints", {}):
                    grouped[key][role + "Colour"] = catalogue[role + "Paints"][colour]
        grouped[key]["lit"].append(bool(int(row[14])))
        grouped[key]["variants"].append(catalogue["styles"][style])
        pose = list(map(float, row[1:13]))
        grouped[key]["matrices"].append([*pose[:3], 0, *pose[3:6], 0, *pose[6:9], 0, *pose[9:], 1])
    return {"house_windows": grouped}
