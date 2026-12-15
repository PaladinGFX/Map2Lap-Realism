// Numbers and names as the page shows them. Pure.
import type {BuildOptions, GroundMode} from "./types";

const GROUND_MODE_LABELS: Record<GroundMode, string> = {
  procedural: "Stylized",
  satellite: "Satellite",
  hybrid: "Hybrid",
};

export function slug(s: string) {
  return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "route";
}

export function fmtTime(seconds: number | null | undefined) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function fmtLap(milliseconds: number) {
  return `${Math.floor(milliseconds / 60000)}:${String(Math.floor(milliseconds / 1000) % 60).padStart(2, "0")}.${String(milliseconds % 1000).padStart(3, "0")}`;
}

export function fmtBytes(bytes: number) {
  const mb = bytes / 1e6;
  return mb >= 1000 ? (mb / 1000).toFixed(2) + " GB" : mb.toFixed(0) + " MB";
}

export function fmtDate(unix: number | null) {
  return unix ? new Date(unix * 1000).toLocaleString("en-GB", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "";
}

export function fmtSize(t: {area_m: [number, number] | null; length_m: number}) {
  return t.area_m ? `${(t.area_m[0] / 1000).toFixed(1)} × ${(t.area_m[1] / 1000).toFixed(1)} km`
                  : `${(t.length_m / 1000).toFixed(2)} km`;
}

export function buildOptionRows(options: Partial<BuildOptions>, area = false) {
  const {terrain_cell_m: grid, ground_quality: textures, parked_cars: cars, auto_stitch: stitch, tree_spacing_m: spacing,
         ground_mode: groundMode, satellite_zoom: zoom, local_ortho_paths: ortho, local_dem_paths: dem,
         local_dem_feather_m: feather, road_smoothing: smoothing, road_crown_pct: crown} = options;
  const onOff = (value?: boolean) => value === undefined ? "—" : value ? "On" : "Off";
  const realism: [string, string][] = [];
  if (groundMode && groundMode !== "procedural") realism.push(["Ground mode", GROUND_MODE_LABELS[groundMode]]);
  if (groundMode && groundMode !== "procedural" && zoom && zoom !== "auto") realism.push(["Satellite zoom", `Z${zoom}`]);
  if (ortho?.length) realism.push(["Local orthophotos", String(ortho.length)]);
  if (dem?.length) realism.push(["Local LiDAR DEM", `${dem.length} (${feather ?? 80} m)`]);
  if (smoothing && smoothing > 0) realism.push(["Road smoothing", `${Math.round(smoothing * 100)}%`]);
  if (crown && crown > 0) realism.push(["Road crown", `${crown.toFixed(1)}%`]);
  return [
    ["Terrain grid", grid === undefined ? "—" : `${grid} m`],
    ["Ground textures", textures?.toUpperCase() ?? "—"],
    ["Infer missing sidewalks", onOff(options.infer_sidewalks ?? true)],
    ["Parked cars", onOff(cars)],
    ["Auto-Stitch", onOff(stitch)],
    ...(area ? [] : [["AI line", onOff(options.generate_ai_line ?? true)]]),
    ["Tree spacing", spacing === undefined ? "—" : spacing === 0 ? "Original" : `Min. ${spacing} m`],
    ...realism,
  ] as const;
}

export const fmtLatLon = (lat: number, lon: number) => `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
export const shortName = (name: string) => name.split(", ").slice(0, 3).join(", ");

/** A clock's minutes after midnight as "hh:mm". Pure. */
export function clockText(minutes: number) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
}
