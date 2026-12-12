import {expect, test} from "bun:test";
import * as THREE from "three";
import type {Hovered, Picked} from "../types";
import {frameOf, markedFrames, type ObjectFrame} from "./objectFrame";
import {Selection} from "./selection";
import {objectsOf} from "./view.fixture";
import type {TrackObjects} from "./trackObjects";

/** A Selection over objects in a scene of its own, the track's index data. */
function selectionOf(objects: TrackObjects, data: unknown, moving = false) {
  return new Selection({scene: new THREE.Scene(), objects, data: () => data as never, moveTool: () => moving,
    materialArea: () => false, changed: () => {}});
}

test("grabbing an already selected object with Transform keeps the entire Add selection", () => {
  const bounds = new THREE.Box3(new THREE.Vector3(), new THREE.Vector3(1, 8, 1));
  const data = {revision: "source", textures: [], objects: {}};
  const objects = Object.assign(objectsOf({data}), {boundsOf: () => bounds, rootOf: (id: string) => id});
  const selection = selectionOf(objects, data, true);
  const source = {id: "trees#0", kind: "Tree", sort: "spruce", position: [0, 0, 0] as [number, number, number]};
  picked(selection, [source, {...source, id: "trees#1"}]);
  const hovered = {...source, at: [0, 0, 0], object: "spruce.bin"} as unknown as Hovered;
  const result = selection.pick({button: 0} as PointerEvent, undefined, hovered)!;
  expect(result.all.map(p => p.id)).toEqual(["trees#0", "trees#1"]);
});

test("rectangle selection takes intersecting loaded objects and Add unions without toggling existing members", () => {
  const boxes = [0, 5, 20].map(x => new THREE.Box3(new THREE.Vector3(x, 0, 0), new THREE.Vector3(x + 1, 1, 1)));
  const objects = Object.assign(objectsOf({}), {
    selectableBounds: function* () { for (let i = 0; i < boxes.length; i++) yield {id: `tile#${i}`, bounds: boxes[i]}; },
  });
  const selection = selectionOf(objects, {objects: {tile: {kinds: ["car", "car", "car"]}}});
  selection.setSelectMode(true);
  const volume = (x: number) => new THREE.Frustum().setFromProjectionMatrix(new THREE.Matrix4().makeScale(1 / x, 1, 1));
  selection.inRectangle(volume(7), false);
  expect(selection.ids()).toEqual(["tile#0", "tile#1"]);
  selection.inRectangle(volume(30), true);
  expect(selection.ids()).toEqual(["tile#0", "tile#1", "tile#2"]);
  selection.inRectangle(volume(2), false);
  expect(selection.ids()).toEqual(["tile#0"]);
});

/** Picks already made, each with a frame, inside selection. */
function picked(selection: Selection, picks: Partial<Picked>[]) {
  const inside = selection as unknown as {picks: Map<string, {box: ObjectFrame; picked: Partial<Picked>}>};
  for (const p of picks) inside.picks.set(p.id!, {box: frameOf(new THREE.Scene(), new THREE.Matrix4(), () => {}), picked: p});
}

test("right-clicking another tree of a marked sort keeps the entire existing selection for its menu", () => {
  const bounds = new THREE.Box3(new THREE.Vector3(0, 0, 0), new THREE.Vector3(1, 8, 1));
  const mesh = new THREE.Mesh(); mesh.userData.info = {i: 0};
  const source = {id: "trees#0", kind: "Tree", sort: "broadleaf", position: [0, 0, 0] as [number, number, number]};
  const data = {revision: "source", textures: [], objects: {}};
  const selection = selectionOf(Object.assign(objectsOf({data}), {boundsOf: () => bounds}), data);
  selection.setAdding(true);
  selection.setSelectMode(true, true);
  selection.setMarked([{sort: "broadleaf"}]);
  picked(selection, [source]);
  const hovered = {...source, id: "trees#1", at: [1, 0, 0], object: "extension/trees/broadleaf.bin"} as unknown as Hovered;
  const pick = selection.pick({button: 2, clientX: 10, clientY: 10} as PointerEvent, {object: mesh} as unknown as THREE.Intersection, hovered)!;
  expect(pick.keeping).toBe(true);
  expect(pick.all.map(p => p.id)).toEqual(["trees#0", "trees#1"]);
  expect(selection.has("trees#0")).toBe(true);
});

test("replacement targets include every highlighted tree once and refuse a mixed object selection", () => {
  const selected = {id: "trees#0", kind: "Tree"};
  const objects = Object.assign(objectsOf({data: {objects: {}}}), {treesOfModel: (model: string) => model === "broadleaf" ? ["trees#0", "trees#1"] : [],
    shownObjectBounds: () => new THREE.Box3()});
  const selection = selectionOf(objects, {objects: {}});
  picked(selection, [selected]);
  expect(selection.replacementTargets([{sort: "broadleaf"}])).toEqual(["trees#0", "trees#1"]);
  selected.kind = "Car";
  expect(selection.replacementTargets([{sort: "broadleaf"}])).toBeNull();
});

test("tree spacing takes only trees from a mixed area selection and tree sorts", () => {
  const objects = Object.assign(objectsOf({data: {objects: {}}}), {
    treesOfModel: (model: string) => model === 'broadleaf' ? ['trees#0', 'trees#1'] : ['trees#2'],
    shownObjectBounds: () => new THREE.Box3()});
  const selection = selectionOf(objects, {objects: {}});
  picked(selection, [{id:'trees#0',kind:'Tree'}, {id:'trees#2',kind:'Bush'}, {id:'cars#0',kind:'Car'}]);
  expect(selection.treeSpacingTargets([{sort:'broadleaf'}, {sort:'bush'}])).toEqual(['trees#0', 'trees#1']);
});

test("scenery sliders retain hidden selected targets and filter mixed selections by kind", () => {
  const data = {objects: {tile: {kinds: ['car', 'car', 'house'], sorts: ['car', 'car', 'house'], parents: [-1, -1, -1]}}};
  const objects = Object.assign(objectsOf({data}), {shownObjectBounds: () => null, treesOfModel: () => []});
  const selection = selectionOf(objects, data);
  picked(selection, [{id: 'trees#0', kind: 'Tree'}, {id: 'tile#0', kind: 'Parked car'}, {id: 'tile#2', kind: 'Building'}]);
  expect(selection.treeSpacingTargets([], ['trees#0'])).toEqual(['trees#0']);
  expect(selection.carDensityTargets([], ['tile#0'])).toEqual(['tile#0']);
});

test("whole-sort deletion omits redundant explicit members while keeping other picked objects", () => {
  const selection = selectionOf(objectsOf({}), null);
  picked(selection, [
    {id: "trees#0", sort: "broadleaf", position: [0, 0, 0]},
    {id: "tile#0", sort: "car", position: [1, 0, 0]},
    {id: "tile#1", sort: "bench", position: [2, 0, 0]},
  ]);
  expect(selection.selectedOutside([{sort: "broadleaf"}, {sort: "bench"}])).toEqual([
    {id: "tile#0", position: [1, 0, 0]},
  ]);
});

test("Smooth road can start on bridge floors, tunnel floors and their asphalt skins", async () => {
  const {ROAD} = await import("./selection");
  for (const name of ["1ROAD_ground_0_0", "1ROAD_deck_0_0", "1WALL_deck_con_0_0", "nocol_road_0_0"]) expect(ROAD.test(name)).toBe(true);
  for (const name of ["1WALL_tunnel_0_0", "1GRASS_ground_0_0", "nocol_water_0_0"]) expect(ROAD.test(name)).toBe(false);
});

test("selection frames follow a long building's footprint on click, after rotation and for its whole sort", () => {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(28, 6, 2));
  mesh.geometry.rotateY(0.7).translate(60, 10, -70);
  const scene = new THREE.Scene();
  const data = {revision: "test", textures: [], objects: {tile: {kinds: ["house"], sorts: ["barn"], parents: [-1], faces: [[[0, 0, 12]]]}}};
  const objects = objectsOf({data, byNumber: new Map([[0, mesh]])});
  const selection = new Selection({scene, objects, data: () => data as never, moveTool: () => false,
    materialArea: () => false, changed: () => {}});
  const hovered = {id: "tile#0", kind: "Building", sort: "barn", at: [60, 10, -70], object: "barn"} as Hovered;

  function expectTight(yaw: number) {
    scene.updateMatrixWorld(true);
    const lines = scene.children[0] as ObjectFrame;
    const local = new THREE.Box3(), inverse = new THREE.Matrix4().makeRotationY(-yaw);
    const transforms = lines.geometry.getAttribute("frameMatrix");
    const world = transforms ? new THREE.Matrix4().fromArray(transforms.array) : lines.matrixWorld;
    const points = (lines.material.uniforms.framePoints?.value as Float32Array | undefined)
      ?? (lines.geometry.attributes.instanceStart as THREE.InterleavedBufferAttribute).data.array;
    for (let k = 0; k < points.length; k += 3) local.expandByPoint(new THREE.Vector3().fromArray(points, k)
      .applyMatrix4(world).applyMatrix4(inverse));
    const size = local.getSize(new THREE.Vector3());
    expect(size.z).toBeCloseTo(2, 4);
    expect(size.x).toBeCloseTo(28, 4);
    expect(size.y).toBeCloseTo(6, 4);
    const expected = new THREE.Vector3(60, 10, -70).applyMatrix4(new THREE.Matrix4().makeRotationY(-0.7));
    expect(local.getCenter(new THREE.Vector3()).distanceTo(expected)).toBeLessThan(0.00005);
  }

  selection.pick({button: 0} as PointerEvent, undefined, hovered);
  expectTight(0.7);
  mesh.geometry.rotateY(0.4);
  selection.reframe();
  expectTight(1.1);
  selection.forget();
  selection.setMarked({sort: "barn"});
  expectTight(1.1);
});

test("each selected corner has short strokes and leaves the middle of every edge open", () => {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(20, 2, 4));
  const data = {revision: "test", textures: [], objects: {tile: {kinds: ["house"], parents: [-1], faces: [[[0, 0, 12]]]}}};
  const scene = new THREE.Scene(), objects = objectsOf({data, byNumber: new Map([[0, mesh]])});
  const selection = new Selection({scene, objects, data: () => data as never, moveTool: () => false,
    materialArea: () => false, changed: () => {}});
  selection.pick({button: 0} as PointerEvent, undefined, {id: "tile#0", at: [0, 0, 0]} as Hovered);
  scene.updateMatrixWorld(true);
  const lines = scene.children[0] as ObjectFrame;
  const start = lines.geometry.getAttribute("instanceStart"), end = lines.geometry.getAttribute("instanceEnd");
  const point = (attribute: typeof start, i: number) => new THREE.Vector3().fromBufferAttribute(attribute, i)
    .applyMatrix4(lines.matrixWorld).divide(new THREE.Vector3(10, 1, 2));
  const corners = new Set<string>();
  for (let i = 0; i < start.count; i++) {
    const a = point(start, i), b = point(end, i);
    expect(a.distanceTo(b)).toBeGreaterThan(0);
    for (const axis of ["x", "y", "z"] as const) expect(a[axis] * b[axis]).toBeGreaterThan(0.25);
    corners.add(a.toArray().map(Math.sign).join(","));
  }
  expect(corners.size).toBe(8);
});

test("the selected object's tint covers only its own faces and clears on deselection", () => {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshLambertMaterial());
  const data = {revision: "test", textures: [], objects: {tile: {kinds: ["wall", "wall"], parents: [-1, -1],
    faces: [[[0, 0, 2]], [[0, 2, 10]]]}}};
  const scene = new THREE.Scene(), objects = objectsOf({data, byNumber: new Map([[0, mesh]])});
  scene.add(mesh);
  const selection = new Selection({scene, objects, data: () => data as never, moveTool: () => false,
    materialArea: () => false, changed: () => {}});
  const material = mesh.material;
  selection.pick({button: 0} as PointerEvent, undefined, {id: "tile#0", at: [0, 0, 0]} as Hovered);
  const overlay = mesh.children.find(child => child instanceof THREE.Mesh) as THREE.Mesh;
  expect(overlay).toBeDefined();
  expect(Array.from(overlay.geometry.index!.array)).toEqual(Array.from(mesh.geometry.index!.array.slice(0, 6)));
  expect((overlay.material as THREE.Material).depthWrite).toBe(false);
  selection.unpick();
  expect(mesh.children).toHaveLength(0);
  expect(mesh.material).toBe(material);
});

test("single and whole-sort corner strokes are three screen pixels wide at both camera distances", () => {
  const poses = [-12, -240].map(z => new THREE.Matrix4().makeTranslation(0, 0, z));
  const scene = new THREE.Scene();
  const frames = [...poses.map(pose => frameOf(scene, pose, () => {})), markedFrames(poses)];
  for (const frame of frames) {
    expect(frame.material.linewidth).toBe(3);
    expect(frame.material.worldUnits).toBe(false);
  }
});
