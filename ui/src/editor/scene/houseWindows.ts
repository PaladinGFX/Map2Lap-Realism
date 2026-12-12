import * as THREE from "three";
import {GLTFLoader} from "three/addons/loaders/GLTFLoader.js";
import type {HouseWindowsEntry} from "../types";
import {WINDOW_COLOUR} from "./nightGlow";
import {modelResources, releaseModel} from "./modelDraw";

const paintFields = new Map<string, "frameColour" | "shutterColour" | "trimColour">([
  ["frame", "frameColour"], ["shutter", "shutterColour"], ["trim", "trimColour"],
]);
type Part = {geometry: THREE.BufferGeometry; material: THREE.MeshStandardMaterial; local: THREE.Matrix4};
type Batch = {part: Part; mesh: THREE.InstancedMesh};
type House = {id: string; anchor?: HouseWindowsEntry["anchor"]; inverse?: THREE.Matrix4; last?: THREE.Matrix4;
  start: number; windows: THREE.Matrix4[]; batches: Batch[]};

/** The first two triangle edges span the wall; its outward axis scales with its linear dimensions. */
function wallFrame(a: THREE.Vector3, b: THREE.Vector3, c: THREE.Vector3) {
  const x = b.clone().sub(a), y = c.clone().sub(a), z = new THREE.Vector3().crossVectors(x, y);
  if (!z.lengthSq()) return null;
  z.multiplyScalar(1 / Math.sqrt(z.length()));
  return new THREE.Matrix4().makeBasis(x, y, z).setPosition(a);
}

const hidden = new THREE.Matrix4().makeScale(0, 0, 0), identity = new THREE.Matrix4();

async function loadOpening(url: string) {
  const response = await fetch(url, {cache: "no-cache"});
  if (!response.ok) throw new Error(`Could not load opening model (HTTP ${response.status})`);
  return (await new GLTFLoader().parseAsync(await response.arrayBuffer(), "")).scene;
}

/** One set of geometry buffers per Blender model. Painted parts carry their own per-instance colour. */
export class HouseWindows {
  private cache = new Map<string, Promise<{parts: Part[]; asset: ReturnType<typeof modelResources>}>>();
  private loaded = new Set<ReturnType<typeof modelResources>>();
  private houses: House[] = [];
  private batches: Batch[] = [];
  private instanceMaterials: THREE.MeshStandardMaterial[] = [];
  private glowing: THREE.MeshStandardMaterial[] = [];
  private night = false;
  private version = 0;
  private instanceBytes = 0;

  constructor(private scene: THREE.Scene, private load = loadOpening,
              private reserve: (bytes: number) => boolean = () => true) {}

  private asset(model: string) {
    let promise = this.cache.get(model);
    if (!promise) {
      promise = this.load(`/api/house-windows/${encodeURIComponent(model)}/original.glb`).then(root => {
        root.updateMatrixWorld(true);
        const asset = modelResources(root), parts: Part[] = [];
        if (this.cache.get(model) !== promise) { releaseModel(asset); return {parts, asset}; }
        if (!this.reserve(asset.bytes)) { releaseModel(asset); throw new Error("Window models exceed the Editor memory limit"); }
        this.loaded.add(asset);
        root.traverse(node => {
          if (!(node instanceof THREE.Mesh)) return;
          const material: THREE.MeshStandardMaterial = node.material;
          parts.push({geometry: node.geometry, material, local: node.matrixWorld.clone()});
        });
        return {parts, asset};
      }).catch(error => {
        if (this.cache.get(model) === promise) this.cache.delete(model);
        throw error;
      });
      this.cache.set(model, promise);
    }
    return promise;
  }

  async sync(entries: Record<string, HouseWindowsEntry>) {
    const version = ++this.version;
    const groups = new Map<string, {model: string; lit: boolean; rows: [string, HouseWindowsEntry][]}>();
    for (const [id, row] of Object.entries(entries)) {
      const byPose = new Map<string, number[][]>();
      row.matrices.forEach((matrix, i) => {
        const model = row.variants?.[i] ?? row.model, lit = row.lit?.[i] === true;
        const key = model + (lit ? "/lit" : "");
        if (!groups.has(key)) groups.set(key, {model, lit, rows: []});
        if (!byPose.has(key)) byPose.set(key, []);
        byPose.get(key)!.push(matrix);
      });
      for (const [key, matrices] of byPose) groups.get(key)!.rows.push([row.owner ?? id, {...row, matrices}]);
    }
    const assets = await Promise.all([...groups.values()].map(async group => ({...group, ...(await this.asset(group.model))})));
    if (version !== this.version) return;
    const groupsWithPaint = assets.map(group => {
      const count = group.rows.reduce((n, [, row]) => n + row.matrices.length, 0);
      const parts = group.parts.map(part => {
        const field = paintFields.get(part.material.name);
        return {part, paint: field && group.rows.some(([, row]) => row[field]) ? field : undefined};
      });
      return {...group, count, parts};
    });
    // The CPU and GPU both retain each matrix and, for painted batches, its RGB attribute.
    const bytes = groupsWithPaint.reduce((n, {parts, count}) =>
      n + count * parts.reduce((m, {paint}) => m + (16 + (paint ? 3 : 0)) * 8, 0), 0);
    if (!this.reserve(bytes - this.instanceBytes)) throw new Error("Window placements exceed the Editor memory limit");
    this.clearBatches();
    this.instanceBytes = bytes;
    for (const {parts, count, rows, lit} of groupsWithPaint) {
      const batches = parts.map(({part, paint}) => {
        let material = part.material;
        if (paint || (lit && material.name === "glass")) {
          material = material.clone();
          this.instanceMaterials.push(material);
        }
        if (paint) material.color.set(0xffffff);
        if (lit && material.name === "glass") {
          material.emissive.set(WINDOW_COLOUR); material.emissiveIntensity = Number(this.night);
          this.glowing.push(material);
        }
        const mesh = new THREE.InstancedMesh(part.geometry, material, count);
        mesh.castShadow = true; mesh.receiveShadow = true;
        this.scene.add(mesh);
        return {part, mesh, paint};
      });
      this.batches.push(...batches);
      let start = 0;
      for (const [id, row] of rows) {
        const {anchor, matrices} = row;
        const windows = matrices.map(a => new THREE.Matrix4().fromArray(a));
        const points = anchor?.points.map(p => new THREE.Vector3().fromArray(p));
        const inverse = points ? wallFrame(points[0], points[1], points[2])?.invert() : undefined;
        this.houses.push({id, anchor, inverse, windows, start, batches});
        for (const {part, mesh, paint} of batches) if (paint) {
          const colour = row[paint];
          const tint = colour ? new THREE.Color(colour) : part.material.color;
          for (let j = 0; j < windows.length; j++) mesh.setColorAt(start + j, tint);
        }
        start += windows.length;
      }
    }
  }

  /** Read the very triangle the house displays after terrain edits, a drag, culling or deletion. */
  follow(byMesh: (i: number) => THREE.Mesh | undefined, gone: ReadonlySet<string>) {
    const changed = new Set<THREE.InstancedMesh>();
    for (const house of this.houses) {
      const {anchor, inverse, id} = house;
      let pose = gone.has(id) ? hidden : identity;
      if (anchor && pose !== hidden) {
        const wall = byMesh(anchor.mesh), geometry = wall?.geometry;
        const index = geometry?.getIndex();
        if (wall?.visible && index && inverse) {
          const vertices = geometry!.getAttribute("position");
          const point = (n: number) => new THREE.Vector3().fromBufferAttribute(vertices, index.getX(anchor.face * 3 + n));
          pose = wallFrame(point(0), point(1), point(2))?.multiply(inverse) ?? hidden;
        } else pose = hidden;
      }
      if (house.last?.equals(pose)) continue;
      house.last = pose.clone();
      for (const {mesh, part} of house.batches) {
        const matrix = new THREE.Matrix4();
        house.windows.forEach((base, j) => mesh.setMatrixAt(house.start + j,
          pose === hidden ? hidden : matrix.multiplyMatrices(pose, base).multiply(part.local)));
        changed.add(mesh);
      }
    }
    for (const mesh of changed) { mesh.instanceMatrix.needsUpdate = true; mesh.computeBoundingSphere(); }
  }

  setNight(on: boolean) {
    if (on === this.night) return;
    this.night = on;
    for (const material of this.glowing) material.emissiveIntensity = Number(on);
  }

  private clearBatches() {
    this.instanceMaterials.forEach(material => material.dispose()); this.instanceMaterials = [];
    this.glowing = [];
    for (const {mesh} of this.batches) { this.scene.remove(mesh); mesh.dispose(); }
    this.batches = []; this.houses = [];
  }

  dispose() {
    this.version++;
    this.clearBatches();
    this.reserve(-this.instanceBytes); this.instanceBytes = 0;
    for (const asset of this.loaded) { this.reserve(-asset.bytes); releaseModel(asset); }
    this.loaded.clear();
    this.cache.clear();
  }
}
