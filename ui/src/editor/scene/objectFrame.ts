// A frame maps the unit cube [-1, 1] to an object's tight upright box in the scene.
import * as THREE from "three";
import {LineMaterial} from "three/addons/lines/LineMaterial.js";
import {LineSegments2} from "three/addons/lines/LineSegments2.js";
import {LineSegmentsGeometry} from "three/addons/lines/LineSegmentsGeometry.js";

/** Transform from the unit cube to a box. Pure. */
export function boxMatrix(box: THREE.Box3) {
  return new THREE.Matrix4().makeScale(...box.getSize(new THREE.Vector3()).multiplyScalar(0.5).toArray())
    .setPosition(box.getCenter(new THREE.Vector3()));
}

/** The convex boundary of the XZ footprint, counter-clockwise. Sorts the supplied points in place. */
function hullOf(points: THREE.Vector2[]) {
  points.sort((a, b) => a.x - b.x || a.y - b.y);
  const half = (from: number, step: number) => {
    const chain: THREE.Vector2[] = [];
    for (let i = from; i >= 0 && i < points.length; i += step) {
      const p = points[i];
      if (chain.at(-1)?.equals(p)) continue;
      while (chain.length >= 2) {
        const a = chain[chain.length - 2], b = chain[chain.length - 1];
        if ((b.x - a.x) * (p.y - a.y) > (b.y - a.y) * (p.x - a.x)) break;
        chain.pop();
      }
      chain.push(p);
    }
    return chain;
  };
  const lower = half(0, 1);
  return lower.length < 2 ? lower : lower.slice(0, -1).concat(half(points.length - 1, -1).slice(0, -1));
}

/** Collect referenced scene vertices while measuring an object. Trees supply their model box and pose directly. */
export class FrameFit {
  private points: THREE.Vector2[] = [];
  placed?: THREE.Matrix4;

  add(point: THREE.Vector3) { this.points.push(new THREE.Vector2(point.x, point.z)); }

  /** Smallest upright box enclosing the footprint and the measured height. */
  matrix(bounds: THREE.Box3) {
    if (this.placed) return this.placed;
    const hull = hullOf(this.points);
    if (hull.length < 2) return boxMatrix(bounds);
    // A minimum-area rectangle has a side on a hull edge. Its four support points advance around the hull
    // as that edge turns, so even a curved wall needs only one circuit after sorting its footprint.
    const supports = [0, 0, 0, 0];
    const axis = new THREE.Vector2(), across = new THREE.Vector2();
    const extent = (direction: THREE.Vector2, sign: number, side: number, first: boolean) => {
      let k = supports[side];
      if (first) {
        for (let j = 1; j < hull.length; j++) if (sign * hull[j].dot(direction) > sign * hull[k].dot(direction)) k = j;
      } else {
        let next = (k + 1) % hull.length;
        while (sign * hull[next].dot(direction) > sign * hull[k].dot(direction)) {
          k = next; next = (k + 1) % hull.length;
        }
      }
      supports[side] = k;
      return hull[k].dot(direction);
    };
    let bestArea = Infinity;
    const best = new THREE.Matrix4();
    for (let i = 0; i < hull.length; i++) {
      axis.subVectors(hull[(i + 1) % hull.length], hull[i]).normalize();
      across.set(-axis.y, axis.x);
      const left = extent(axis, -1, 0, i === 0), right = extent(axis, 1, 1, i === 0);
      const near = extent(across, -1, 2, i === 0), far = extent(across, 1, 3, i === 0);
      const area = (right - left) * (far - near);
      if (area >= bestArea) continue;
      bestArea = area;
      const x = (right + left) / 2, z = (far + near) / 2;
      best.makeRotationY(-Math.atan2(axis.y, axis.x))
        .scale(new THREE.Vector3((right - left) / 2, (bounds.max.y - bounds.min.y) / 2, (far - near) / 2))
        .setPosition(axis.x * x + across.x * z, (bounds.min.y + bounds.max.y) / 2, axis.y * x + across.y * z);
    }
    return best;
  }
}

/** Short arms and rounded elbows at each of the eight corners of a unit cube. Pure. */
function cornerStrokes() {
  const vertices: number[] = [];
  const line = (a: THREE.Vector3, b: THREE.Vector3) => vertices.push(a.x, a.y, a.z, b.x, b.y, b.z);
  for (const x of [-1, 1]) for (const y of [-1, 1]) for (const z of [-1, 1]) {
    const corner = new THREE.Vector3(x, y, z);
    const tips = (["x", "y", "z"] as const).map(axis => {
      const tip = corner.clone(), end = corner.clone();
      tip[axis] *= 0.96;
      end[axis] *= 0.72;  // 14% of an edge at each end leaves its middle open.
      line(tip, end);
      return tip;
    });
    for (let i = 0; i < 3; i++) {
      const a = tips[i], b = tips[(i + 1) % 3];
      const mid = a.clone().lerp(b, 0.5).lerp(corner, 0.5);
      line(a, mid); line(mid, b);
    }
  }
  return new Float32Array(vertices);
}
const STROKES = cornerStrokes();
const CORNERS = new LineSegmentsGeometry().setPositions(STROKES);
const frameMaterial = () => new LineMaterial({color: "#ffd56a", linewidth: 3, worldUnits: false, transparent: true,
  depthTest: false, depthWrite: false, toneMapped: false});

export function frameOf(scene: THREE.Scene, matrix: THREE.Matrix4, changed: () => void) {
  const lines = new LineSegments2(CORNERS, frameMaterial());
  lines.matrixAutoUpdate = false;
  lines.matrix.copy(matrix);
  lines.renderOrder = 2;
  scene.add(lines);
  changed();
  return lines;
}

/** All marked objects in one draw, using the same corner strokes as individual picks. */
export function markedFrames(matrices: THREE.Matrix4[]) {
  const transforms = new Float32Array(matrices.length * 16);
  matrices.forEach((matrix, i) => matrix.toArray(transforms, i * 16));
  // Each wide stroke is one instanced quad with round caps. Repeat each object's matrix for a full
  // set of strokes on the GPU so a marked forest uploads only one transform per tree.
  const strokesPerFrame = STROKES.length / 6;
  const geometry = new LineSegmentsGeometry();
  geometry.setAttribute("frameMatrix", new THREE.InstancedBufferAttribute(transforms, 16, false, strokesPerFrame));
  geometry.instanceCount = matrices.length * strokesPerFrame;
  geometry.boundingSphere = new THREE.Sphere(new THREE.Vector3(), Infinity);
  const material = frameMaterial();
  material.uniforms.framePoints = {value: STROKES};
  material.vertexShader = material.vertexShader
    .replace("attribute vec3 instanceStart;", `attribute mat4 frameMatrix;
      uniform vec3 framePoints[${2 * strokesPerFrame}];
      #define instanceStart (frameMatrix * vec4(framePoints[2 * (gl_InstanceID % ${strokesPerFrame})], 1.0)).xyz`)
    .replace("attribute vec3 instanceEnd;",
      `#define instanceEnd (frameMatrix * vec4(framePoints[2 * (gl_InstanceID % ${strokesPerFrame}) + 1], 1.0)).xyz`);
  const lines = new LineSegments2(geometry, material);
  lines.frustumCulled = false;  // Instances stand across the track, the shared corner geometry is at the origin.
  lines.renderOrder = 2;
  return lines;
}

export type ObjectFrame = ReturnType<typeof frameOf>;

export function removeFrame(scene: THREE.Scene, frame: ObjectFrame, changed: () => void) {
  scene.remove(frame);
  frame.material.dispose();
  changed();
}
