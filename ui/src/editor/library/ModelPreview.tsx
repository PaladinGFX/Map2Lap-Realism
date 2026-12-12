import {useEffect, useRef, useState} from "react";
import * as THREE from "three";
import {GLTFLoader} from "three/addons/loaders/GLTFLoader.js";
import {OrbitControls} from "three/addons/controls/OrbitControls.js";
import styles from "./ModelPreview.module.css";
import {modelEnvironment, modelLight, modelPreviewScene} from "../scene/modelLighting";

type Point = [number, number, number];
type WindowPick = {address: Point; matrix: number[]; bounds: [Point, Point]};

type Viewer = {renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera;
  controls: OrbitControls; file?: File; windows: WindowPick[]; hiddenWindows: Point[]; light: ReturnType<typeof modelLight>; releaseModel: (() => void) | null};

/** A GLB preview with its native alpha materials, turned by dragging and zoomed by the wheel; this canvas owns and disposes only its own decoded asset.
    The view stays where it was turned when the url changes (another geometry level or colour of the same model keeps its bounds). */
export function ModelPreview({url, file, height, elevated = false, onPickRoof, onPickWindow}: {url?: string; file?: File; height?: number; elevated?: boolean;
  onPickRoof?: (x: number, z: number) => void; onPickWindow?: (address: Point, removed: Point[]) => void}) {
  const host = useRef<HTMLDivElement>(null);
  const turned = useRef<{position: THREE.Vector3; target: THREE.Vector3} | null>(null);
  const viewer = useRef<Viewer | null>(null);
  const [moved, setMoved] = useState(false);     // (the hint that it turns stands until it has been turned once)
  const clickOrigin = useRef<{id: number; x: number; y: number} | null>(null);
  function pick(event: React.PointerEvent<HTMLDivElement>) {
    const start = clickOrigin.current, view = viewer.current;
    clickOrigin.current = null;
    if (!start || start.id !== event.pointerId || !(onPickRoof || onPickWindow) || !view?.releaseModel || view.file !== file ||
        Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return;
    const rect = view.renderer.domElement.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2((event.clientX - rect.left) / rect.width * 2 - 1,
      1 - (event.clientY - rect.top) / rect.height * 2), view.camera);
    const hit = ray.intersectObjects(view.scene.children, true)[0];
    if (hit && hit.object instanceof THREE.Mesh) {
      const material = Array.isArray(hit.object.material) ? hit.object.material[hit.face?.materialIndex ?? 0] : hit.object.material;
      if (onPickWindow && !material.userData.houseRoof) {
        for (const window of view.windows) {
          const matrix = new THREE.Matrix4().fromArray(window.matrix);
          const normal = new THREE.Vector3().setFromMatrixColumn(matrix, 2);
          if (normal.dot(ray.ray.direction) >= 0) continue;
          // The pick uses the nearest rendered surface. Allow the centimetre between paint and its mounting plane.
          const pad = .025 / normal.length();
          const point = hit.point.clone().applyMatrix4(matrix.invert());
          const [lo, hi] = window.bounds;
          if (point.x >= lo[0] && point.x <= hi[0] && point.y >= lo[1] && point.y <= hi[1] &&
              point.z >= lo[2] - pad && point.z <= hi[2] + pad) {
            onPickWindow(window.address, view.hiddenWindows);
            break;
          }
        }
      } else if (material.userData.houseRoof) onPickRoof?.(hit.point.x, hit.point.z);
    }
  }
  useEffect(() => {
    const element = host.current!, renderer = new THREE.WebGLRenderer({antialias: true, alpha: true});
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(element.clientWidth, element.clientHeight);
    element.appendChild(renderer.domElement);
    const light = modelLight(renderer);
    const scene = modelPreviewScene(renderer), camera = new THREE.PerspectiveCamera(40, element.clientWidth / element.clientHeight, .01, 1000);
    const observer = new ResizeObserver(() => {
      if (!element.clientWidth || !element.clientHeight) return;
      renderer.setSize(element.clientWidth, element.clientHeight);
      camera.aspect = element.clientWidth / element.clientHeight; camera.updateProjectionMatrix();
      renderer.render(scene, camera);
    });
    observer.observe(element);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enablePan = false;
    controls.addEventListener("change", () => {
      turned.current = {position: camera.position.clone(), target: controls.target.clone()};
      renderer.render(scene, camera);
    });
    controls.addEventListener("start", () => setMoved(true));     // (a drag or the wheel by the user: update() at loading changes it too)
    const context: Viewer = {renderer, scene, camera, controls, light, windows: [], hiddenWindows: [], releaseModel: null};
    viewer.current = context;
    return () => {
      viewer.current = null; observer.disconnect(); controls.dispose(); context.releaseModel?.();
      light.dispose(); renderer.dispose(); renderer.domElement.remove();
    };
  }, []);

  // Geometry/colour changes replace the decoded asset, retaining the canvas, environment and controls.
  // Building the same WebGL context and reflection map repeatedly also stalled software-rendered imports.
  useEffect(() => {
    const context = viewer.current!;
    const {renderer, scene, camera, controls, light} = context;
    let stopped = false;
    const geometries = new Set<THREE.BufferGeometry>(), materials = new Set<THREE.Material>(), textures = new Set<THREE.Texture>();
    const source = file ? URL.createObjectURL(file) : url!;
    void new GLTFLoader().loadAsync(source).then(gltf => {
      const release = () => {
        gltf.scene.removeFromParent();
        for (const g of geometries) g.dispose();
        for (const m of materials) m.dispose();
        for (const t of textures) t.dispose();
      };
      gltf.scene.traverse(node => {
        if (!(node instanceof THREE.Mesh)) return;
        geometries.add(node.geometry);
        for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
          materials.add(material);
          for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value);
        }
      });
      if (stopped || viewer.current !== context) { release(); return; }
      modelEnvironment(materials, light.texture);
      context.releaseModel?.(); context.releaseModel = release;
      context.file = file;
      context.windows = gltf.asset.extras?.windowPicks ?? [];
      context.hiddenWindows = gltf.asset.extras?.hiddenWindows ?? [];
      scene.add(gltf.scene);
      const bounds = new THREE.Box3().setFromObject(gltf.scene), middle = bounds.getCenter(new THREE.Vector3());
      const size = Math.max(...bounds.getSize(new THREE.Vector3()).toArray(), .01);
      const offset = new THREE.Vector3(.3, .15, 1.8).multiplyScalar(size);
      if (elevated) {
        const halfFov = THREE.MathUtils.degToRad(camera.fov / 2);
        const limitingAngle = Math.min(halfFov, Math.atan(Math.tan(halfFov) * camera.aspect));
        const radius = bounds.getBoundingSphere(new THREE.Sphere()).radius;
        // Fit the whole house from the elevated angle, with a little room around the roof and foundation.
        offset.set(.9, .8, 1.25).setLength(1.05 * radius / Math.sin(limitingAngle));
      }
      camera.position.copy(turned.current?.position ?? middle.clone().add(offset));
      controls.target.copy(turned.current?.target ?? middle);
      controls.minDistance = size * .2; controls.maxDistance = size * 8;
      camera.near = size / 1000; camera.far = size * 20; camera.updateProjectionMatrix();
      controls.update();
      renderer.render(scene, camera);
    }).catch(() => {});
    return () => {
      stopped = true;
      if (file) URL.revokeObjectURL(source);
    };
  }, [url, file, elevated]);
  return <div className={styles.preview} style={height ? {height} : undefined} aria-label="Model preview">
    <div className={styles.canvas} data-removing={!!onPickWindow} ref={host}
      onPointerDownCapture={e => { clickOrigin.current = (onPickRoof || onPickWindow) && e.button === 0 && e.isPrimary
        ? {id: e.pointerId, x: e.clientX, y: e.clientY} : null; }}
      onPointerMoveCapture={e => { const p = clickOrigin.current;
        if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) > 4) clickOrigin.current = null; }}
      onPointerCancelCapture={() => { clickOrigin.current = null; }} onPointerUpCapture={pick} />
    {onPickWindow ? <span className={styles.hint}>Click a window to remove · drag to turn</span> : onPickRoof ? <span className={styles.hint}>Click roof to move chimney · drag to turn</span> : !moved && <span className={styles.hint}><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4"
      fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>Drag to turn · wheel to zoom</span>}
  </div>;
}
