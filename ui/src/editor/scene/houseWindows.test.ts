import {expect, test} from "bun:test";
import * as THREE from "three";
import {HouseWindows} from "./houseWindows";

test("two house colours share window geometry; each painted part uses its own tint and follows its loaded wall", async () => {
  const scene = new THREE.Scene(), source = new THREE.Group(), requested: string[] = [];
  for (const name of ["glass", "frame", "shutter"]) {
    const material = new THREE.MeshStandardMaterial({color: 0x997755, name});
    source.add(new THREE.Mesh(new THREE.BoxGeometry(), material));
  }
  const renderer = new HouseWindows(scene, async url => { requested.push(url); return source; });
  const matrix = new THREE.Matrix4().makeTranslation(3, 5, 0).toArray();
  const anchor = {mesh: 0, face: 0, points: [[0, 0, 0], [1, 0, 0], [1, 1, 0]]};
  const house = {model: "alpine", colour: "", matrices: [matrix], anchor};
  await renderer.sync({one: house, two: {...house, colour: "red", frameColour: "#992222", shutterColour: "#634440"}});
  const wall = new THREE.Mesh(new THREE.BufferGeometry().setIndex([0, 1, 2]));
  const positions = new THREE.Float32BufferAttribute(anchor.points.flat(), 3);
  wall.geometry.setAttribute("position", positions);
  renderer.follow(() => wall, new Set());
  expect(requested).toEqual(["/api/house-windows/alpine/original.glb"]);
  expect(scene.children.length).toBe(3);
  const frames = scene.children.find(x => (x as THREE.Mesh<THREE.BufferGeometry, THREE.Material>).material.name === "frame") as THREE.InstancedMesh;
  const glass = scene.children[0] as THREE.InstancedMesh;
  const shutters = scene.children[2] as THREE.InstancedMesh;
  expect(frames.count).toBe(2);
  expect(glass.instanceColor).toBeNull();
  const colour = new THREE.Color();
  shutters.getColorAt(0, colour); expect(colour.getHexString()).toBe("997755");
  shutters.getColorAt(1, colour); expect(colour.getHexString()).toBe("634440");
  frames.getColorAt(0, colour); expect(colour.getHexString()).toBe("997755");
  frames.getColorAt(1, colour); expect(colour.getHexString()).toBe("992222");
  for (let i=0; i<3; i++) positions.setY(i, positions.getY(i) + 7);
  renderer.follow(() => wall, new Set(["two"]));
  const result = new THREE.Matrix4();
  frames.getMatrixAt(0, result); expect(result.elements[13]).toBe(12);
  frames.getMatrixAt(1, result); expect(result.determinant()).toBe(0);
  renderer.dispose();
  expect(scene.children.length).toBe(0);
});

test("Alpine shutter poses use one asset per pose and warm only designated panes at night", async () => {
  const scene = new THREE.Scene(), urls: string[] = [];
  const windows = new HouseWindows(scene, async url => {
    urls.push(url);
    const group = new THREE.Group();
    for (const name of ["glass", "shutter"]) group.add(new THREE.Mesh(new THREE.BoxGeometry(), new THREE.MeshStandardMaterial({name})));
    return group;
  });
  const matrix = new THREE.Matrix4().toArray();
  await windows.sync({house: {model: "alpine", colour: "", matrices: [matrix, matrix, matrix, matrix],
    variants: ["alpine", "alpine", "alpine_half", "alpine_closed"], lit: [true, false, true, false]}});
  expect(new Set(urls).size).toBe(3);
  const materials = scene.children.map(mesh => (mesh as THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>).material);
  windows.setNight(true);
  expect(materials.filter(m => m.emissive.getHex() && m.emissiveIntensity).map(m => m.name)).toEqual(["glass", "glass"]);
  windows.setNight(false);
  expect(materials.every(m => !m.emissive.getHex() || !m.emissiveIntensity)).toBe(true);
  windows.dispose();
});
