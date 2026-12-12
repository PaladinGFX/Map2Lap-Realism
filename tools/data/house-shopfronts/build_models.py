"""Recreate the nine mounted shopfronts and signs with blender -b -P build_models.py."""
import math
from pathlib import Path

import bpy
from mathutils import Euler, Vector

DEST = Path(__file__).resolve().parents[3] / "assets" / "house-shopfronts"


def material(role, rgb):
    """Create a matte sRGB paint in Blender, retaining the runtime material role."""
    name = f"{role} {rgb}"
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    srgb = [c / 255 for c in bytes.fromhex(rgb)]
    rgba = tuple(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in srgb) + (1.,)
    mat.diffuse_color = rgba
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = rgba
    shader.inputs["Roughness"].default_value = .85
    mat["map2lap_role"] = role
    return mat


def mesh(part, points, faces, mat):
    """Store the input GLB coordinates as Blender mesh coordinates."""
    data = bpy.data.meshes.new(part)
    data.from_pydata([(x, -z, y) for x, y, z in points], [], faces)
    data.update()
    obj = bpy.data.objects.new(part, data)
    collection.objects.link(obj)
    data.materials.append(mat)
    return obj


def plate(part, outline, rear, front, mat, *, side=False):
    """Extrude a CCW outline in the front plane, optionally onto both sides of a blade."""
    n = len(outline)
    points = [(x, y, depth) for depth in (rear, front) for x, y in outline]
    if side:
        points = [(-depth, y, x) for x, y, depth in points]
    faces = [list(reversed(range(n))), list(range(n, 2 * n))]
    faces.extend((i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n))
    return mesh(part, points, faces, mat)


def box(part, x0, x1, y0, y1, rear, front, mat):
    return plate(part, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], rear, front, mat)


def relief(part, outline, front, mat):
    return mesh(part, [(x, y, front) for x, y in outline], [list(range(len(outline)))], mat)


def beam(part, a, b, width, material):
    """Rectangular tube pointing from a to b in the YZ plane."""
    delta = Vector(b) - Vector(a)
    normal = Vector((0., delta.z, -delta.y)).normalized() * (width / 2)
    across = Vector((width / 2, 0., 0.))
    points = [Vector(p) + u * across + v * normal for p in (a, b) for u, v in ((-1,-1),(1,-1),(1,1),(-1,1))]
    return mesh(part, points, [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)], material)


def shopfront(style):
    alpine = style == "shop_alpine"
    frame = material("frame", {"shop_picture":"535c5b", "shop_transom":"49665c",
                               "shop_awning":"7d6a53", "shop_alpine":"946746"}[style])
    glass = material("glass", "465e68")
    trim = material("trim", "684b37" if alpine else "384540")
    shine = material("reflection", "58717b")
    width = .12 if alpine else .062
    box("Recessed glazing", -1.2, 1.2, -.9, .9, 0., .035, glass)
    for x in (-1.2, 1.2 - width):
        box("Jamb", x, x + width, -.9, .9, .034, .093, frame)
    box("Head", -1.2 + width, 1.2 - width, .9 - width, .9, .034, .093, frame)
    box("Sill", -1.2, 1.2, -.9, -.9 + width, .093, .13, frame)
    box("Bottom rail", -1.2 + width, 1.2 - width, -.9, -.9 + width, .034, .093, frame)
    relief("Sky glint", [(-1.03, .02), (-1.03, -.14), (-.46, .71), (-.57, .71)], .036, shine)
    if style in ("shop_alpine", "shop_transom"):
        head = .46 if alpine else .39
        box("Transom rail", -1.2 + width, 1.2 - width, head, head + .065, .035, .097, frame)
        if alpine:
            for x in (-.40, .40):
                box("Mullion", x-.038, x+.038, -.64, .79, .035, .097, frame)
            box("Panelled breast", -1.08, 1.08, -.79, -.58, .035, .083, frame)
            for x in (-.74, 0., .74):
                plate("Raised timber panel", [(x-.28,-.70),(x-.24,-.75),(x+.24,-.75),(x+.28,-.70),
                                              (x+.24,-.65),(x-.24,-.65)], .083, .091, trim)
            box("Drip cap", -1.2, 1.2, .79, .84, .093, .142, frame)
        else:
            box("Meeting stile", -.029, .029, -.84, head, .035, .087, frame)
            for x in (-.57, 0., .57):
                box("Transom glazing bar", x-.016, x+.016, head+.065, .84, .035, .077, frame)
    if style == "shop_awning":
        fabric = material("fabric", "96665a")
        metal = material("hardware", "444947")
        box("Roller hood", -1.2, 1.2, .825, .9, .04, .135, metal)
        for x in (-1.09, 1.09):
            beam("Folding awning arm", (x,.39,.09), (x,.59,.56), .031, metal)
        # Closed canvas cross-section includes the underside and its straight valance.
        yz = [(.865,.078), (.615,.62), (.47,.62), (.47,.602), (.599,.602), (.844,.078)]
        points = [(x,y,z) for x in (-1.2,1.2) for y,z in yz]
        n = len(yz)
        faces = [tuple(reversed(range(n))), tuple(range(n,2*n))]
        faces.extend((i,(i+1)%n,n+(i+1)%n,n+i) for i in range(n))
        mesh("Canvas and valance", points, faces, fabric)


def wall_sign(style):
    if style == "sign_fascia":
        board, edge = material("board","415c55"), material("trim","9c8660")
        box("Fascia case", -1.8, 1.8, -.25, .25, 0., .105, board)
        for y in (-.235, .217):
            box("Brass edge bead", -1.78, 1.78, y, y+.018, .105, .122, edge)
    elif style == "sign_carved":
        board, edge = material("board","815c40"), material("trim","b89165")
        outline = [(-1.1,-.12),(-.98,-.19),(-.89,-.30),(-.54,-.27),(0,-.335),(.54,-.27),
                   (.89,-.30),(.98,-.19),(1.1,-.12),(1.1,.12),(.98,.19),(.89,.30),
                   (.54,.27),(0,.335),(-.54,.27),(-.89,.30),(-.98,.19),(-1.1,.12)]
        plate("Carved shield edge", outline, 0., .128, edge)
        plate("Painted shield", [(x*.977,y*.90) for x,y in outline], .128, .15, board)
        for x in (-.96,.96):
            relief("Carved diamond", [(x-.047,0),(x,-.058),(x+.047,0),(x,.058)], .151, edge)
    else:
        board, bolts = material("board","626d72"), material("hardware","c1bba6")
        plate("Folded metal plate", [(-.85,-.22),(-.82,-.25),(.82,-.25),(.85,-.22),
                                    (.85,.22),(.82,.25),(-.82,.25),(-.85,.22)], 0., .065, board)
        for x in (-.785,.785):
            for y in (-.19,.19):
                plate("Fixing stud", [(x+.015*math.cos(i*math.pi/3),y+.015*math.sin(i*math.pi/3))
                                      for i in range(6)], .065,.073,bolts)


def projecting_sign(style):
    metal = material("hardware","474743")
    if style == "blade_hotel":
        board, rim = material("board","604747"), material("trim","9c896a")
        # Double-sided folded sign with wall brackets at both ends.
        outline = [(.20,-.77),(.255,-.825),(.785,-.825),(.84,-.77),(.84,.77),
                   (.785,.825),(.255,.825),(.20,.77)]
        plate("Folded gilt edging",outline,-.061,.061,rim,side=True)
        for y in (-.61,.61):
            box("Mounting foot",-.09,.09,y-.085,y+.085,0.,.028,metal)
            box("Bracket",-.033,.033,y-.035,y+.035,.028,.22,metal)
        inset = [(.52+(x-.52)*.90,y*.955) for x,y in outline]
        plate("Double enamel face",inset,-.071,.071,board,side=True)
    else:
        board, edge = material("board","455247"), material("trim","aa8c54")
        box("Wall plate",-.065,.065,-.20,.43,0.,.045,metal)
        beam("Hanging rail", (0,.39,.033), (0,.39,.984), .038, metal)
        beam("Forged brace", (0,-.12,.04), (0,.38,.53), .029, metal)
        # A polygonal scroll in the side plane, kept as one ribbon instead of intersecting rods.
        yz = [(.35,.10),(.32,.08),(.248,.085),(.199,.14),(.21,.207),(.27,.247),
              (.326,.227),(.341,.183),(.323,.151),(.29,.146)]
        scroll = []
        for i,(y,z) in enumerate(yz):
            a = Vector(yz[max(0,i-1)])
            b = Vector(yz[min(len(yz)-1,i+1)])
            d = (b-a).normalized()
            scroll.append(((z+d.x*.013,y-d.y*.013),(z-d.x*.013,y+d.y*.013)))
        outline = [p for p,_ in scroll] + [q for _,q in reversed(scroll)]
        if sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(outline,outline[1:]+outline[:1]))<0:
            outline.reverse()
        plate("Forged scroll",outline,-.025,.025,metal,side=True)
        for z in (.29,.81):
            box("Hanger",-.013,.013,.112,.39,z-.014,z+.014,metal)
        outline = [(.16,-.28),(.21,-.33),(.37,-.34),(.55,-.42),(.73,-.34),(.89,-.33),
                   (.94,-.28),(.94,.01),(.88,.09),(.70,.10),(.55,.143),(.40,.10),(.22,.09),(.16,.01)]
        plate("Gilded edge",outline,-.034,.034,edge,side=True)
        plate("Painted inn board",[(.55+(x-.55)*.935,-.14+(y+.14)*.91) for x,y in outline],
              -.043,.043,board,side=True)


def export(style):
    """Export a joined game copy with canonical paint names; keep authored parts editable."""
    originals = list(collection.objects)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in originals:
        copy = obj.copy()
        copy.data = obj.data.copy()
        scene.collection.objects.link(copy)
        copy.select_set(True)
        bpy.context.view_layer.objects.active = copy
    bpy.ops.object.join()
    joined = bpy.context.view_layer.objects.active
    joined.name = style
    mats = {slot.material: slot.material.name for slot in joined.material_slots}
    for mat in mats:
        mat.name = mat["map2lap_role"]
    bpy.ops.export_scene.gltf(filepath=str(DEST / (style + ".glb")), use_selection=True,
                              export_format="GLB", export_texcoords=False, export_animations=False,
                              export_extras=False, export_cameras=False, export_lights=False)
    for mat,name in mats.items():
        mat.name = name
    bpy.data.objects.remove(joined,do_unlink=True)


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
DEST.mkdir(parents=True,exist_ok=True)
styles = [("shop_picture",-4.05,1.25),("shop_transom",-1.35,1.25),("shop_alpine",1.35,1.25),("shop_awning",4.05,1.25),
          ("sign_fascia",-3.65,-.64),("sign_carved",-.52,-.64),("sign_metal",1.70,-.64),
          ("blade_hotel",3.67,-.64),("blade_inn",5.04,-.64)]
for style,x,height in styles:
    collection = bpy.data.collections.new(style)
    scene.collection.children.link(collection)
    if style.startswith("shop_"):
        shopfront(style)
    elif style.startswith("sign_"):
        wall_sign(style)
    else:
        projecting_sign(style)
    export(style)
    mount = bpy.data.objects.new(style+" mount", None)
    collection.objects.link(mount)
    mount.empty_display_size = .08
    for part in collection.objects:
        if part != mount:
            part.parent = mount
    mount.location = (x,0.,height)
    if style.startswith("blade_"):
        mount.rotation_euler.z = math.radians(-60)

bpy.data.orphans_purge(do_recursive=True)
bpy.ops.object.select_all(action="DESELECT")
for area in bpy.context.screen.areas:
    if area.type == "VIEW_3D":
        space = area.spaces.active
        space.overlay.show_overlays = False
        space.shading.color_type = "MATERIAL"
        space.shading.light = "STUDIO"
        space.shading.show_cavity = True
        space.region_3d.view_rotation = Euler((math.radians(84),0.,math.radians(6))).to_quaternion()
        space.region_3d.view_location = (0.,0.,.30)
        space.region_3d.view_distance = 13.
        space.region_3d.view_perspective = "ORTHO"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(DEST/"shopfronts-and-signs.blend"), compress=True)
