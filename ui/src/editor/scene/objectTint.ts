import * as THREE from "three";
import type {Piece} from "./trackObjects";

// Warm the original textured colour of an individual draw slot. Other slots keep white.
const SELECTED = new THREE.Color(1.38, 1.12, 0.79);
const NORMAL = new THREE.Color(1, 1, 1);
export function tintSlot(mesh: THREE.InstancedMesh, slot: number, selected: boolean) {
  if (!selected && !mesh.instanceColor) return;
  mesh.setColorAt(slot, selected ? SELECTED : NORMAL);
  mesh.instanceColor!.needsUpdate = true;
}

/** One translucent overlay per source mesh, restricted to the selected objects' triangle ranges. */
export class ObjectTint {
  private overlays = new Map<THREE.Mesh, {overlay: THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>; key: string}>();

  set(pieces: Iterable<Piece>, meshAt: (i: number) => THREE.Mesh | undefined) {
    const wanted = new Map<THREE.Mesh, Piece[]>();
    for (const piece of pieces) {
      const mesh = meshAt(piece.mesh);
      if (!mesh?.geometry.index || mesh.userData.info?.model) continue;
      const ranges = wanted.get(mesh);
      if (ranges) ranges.push(piece);
      else wanted.set(mesh, [piece]);
    }
    for (const mesh of this.overlays.keys()) if (!wanted.has(mesh)) this.remove(mesh);
    for (const [mesh, ranges] of wanted) {
      const index = mesh.geometry.index!;
      ranges.sort((a, b) => a.from - b.from);
      const key = index.version + "/" + ranges.map(p => p.from + "-" + p.end).join(",");
      if (this.overlays.get(mesh)?.key === key) continue;
      this.remove(mesh);
      const indices: number[] = [];
      let last = 0;
      for (const {from, end} of ranges) {
        for (let k = Math.max(last, from) * 3; k < end * 3; k++) indices.push(index.getX(k));
        last = Math.max(last, end);
      }
      const geometry = new THREE.BufferGeometry().setIndex(indices);
      geometry.setAttribute("position", mesh.geometry.getAttribute("position"));
      const source = mesh.material as THREE.MeshLambertMaterial;
      const material = new THREE.MeshBasicMaterial({color: "#ffcf74", transparent: true, opacity: 0.14,
        depthWrite: false, side: source.side, depthFunc: source.depthWrite ? THREE.EqualDepth : THREE.LessEqualDepth});
      // Opaque and cutout fragments only tint where the source wrote depth. Blended glass keeps its texture alpha.
      if (!source.depthWrite && mesh.geometry.hasAttribute("uv")) {
        geometry.setAttribute("uv", mesh.geometry.getAttribute("uv"));
        material.map = source.map;
        material.opacity *= source.opacity;
        material.alphaTest = source.alphaTest * material.opacity;
      }
      const overlay = new THREE.Mesh(geometry, material);
      overlay.name = "Selected faces";
      overlay.raycast = () => {};
      overlay.frustumCulled = false;  // Live position attributes can move during Transform.
      overlay.renderOrder = 1;
      mesh.add(overlay);
      this.overlays.set(mesh, {key, overlay});
    }
  }

  private remove(mesh: THREE.Mesh) {
    const overlay = this.overlays.get(mesh)?.overlay;
    if (!overlay) return;
    mesh.remove(overlay);
    overlay.geometry.deleteAttribute("position");
    overlay.geometry.deleteAttribute("uv");
    overlay.geometry.dispose();
    overlay.material.dispose();
    this.overlays.delete(mesh);
  }
}
