import {useEffect, useEffectEvent, useState} from "react";
import {get, post} from "../api";
import type {BuildOptions, BuildStatus, CodeContent, Track} from "../types";

const POLL_MS = 1000, RETRY_MS = 2000;

export const WIDTH_RANGE = [30, 400, 10] as const;
export const DEM_FEATHER_RANGE = [50, 150, 10] as const;
export const ROAD_SMOOTHING_RANGE = [0, 100, 5] as const;
export const ROAD_CROWN_RANGE = [0, 2, 0.5] as const;

export const NEW_TRACK_OPTIONS: BuildOptions = {
  infer_sidewalks: true,
  terrain_cell_m: 2,
  parked_cars: true,
  tree_spacing_m: 2,
  ground_quality: "sd",
  auto_stitch: false,
  generate_ai_line: true,
  ground_mode: "hybrid",
  satellite_zoom: "auto",
  local_dem_paths: [],
  local_dem_feather_m: 80,
  local_ortho_paths: [],
  road_smoothing: 0.5,
  road_crown_pct: 1.5,
};

/** Portable build options from o encoded into shareable track codes (excludes local file paths). Pure. */
export function codeOptionsOf(o: BuildOptions) {
  return {
    infer_sidewalks: o.infer_sidewalks,
    terrain_cell_m: o.terrain_cell_m,
    parked_cars: o.parked_cars,
    tree_spacing_m: o.tree_spacing_m,
    ground_quality: o.ground_quality,
    auto_stitch: o.auto_stitch,
    generate_ai_line: o.generate_ai_line,
    ground_mode: o.ground_mode,
    satellite_zoom: o.satellite_zoom,
    road_smoothing: o.road_smoothing,
    road_crown_pct: o.road_crown_pct,
  };
}

/** Build options restored from decoded code c, keeping local-only GeoTIFF paths cleared. Pure. */
export function optionsFromCode(c: CodeContent): BuildOptions {
  return {
    infer_sidewalks: c.infer_sidewalks ?? true,
    terrain_cell_m: c.terrain_cell_m ?? 2,
    parked_cars: c.parked_cars ?? true,
    tree_spacing_m: c.tree_spacing_m ?? 0,
    ground_quality: c.ground_quality ?? "sd",
    auto_stitch: c.auto_stitch ?? false,
    generate_ai_line: c.generate_ai_line ?? true,
    ground_mode: c.ground_mode ?? "procedural",
    satellite_zoom: c.satellite_zoom ?? "auto",
    local_dem_paths: [],
    local_dem_feather_m: 80,
    local_ortho_paths: [],
    road_smoothing: c.road_smoothing ?? 0,
    road_crown_pct: c.road_crown_pct ?? 0,
  };
}

/** Build options restored from track picked merged with pending rebuild overrides. Pure. */
export function trackBuildOptions(picked?: Track, overrides?: Partial<BuildOptions>): BuildOptions {
  return {
    infer_sidewalks: picked?.infer_sidewalks ?? true,
    terrain_cell_m: picked?.terrain_cell_m ?? 2,
    parked_cars: picked?.parked_cars ?? true,
    tree_spacing_m: picked?.tree_spacing_m ?? 0,
    ground_quality: picked?.ground_quality ?? "sd",
    auto_stitch: picked?.auto_stitch ?? false,
    generate_ai_line: picked?.generate_ai_line ?? true,
    ground_mode: picked?.ground_mode ?? "procedural",
    satellite_zoom: picked?.satellite_zoom ?? "auto",
    local_dem_paths: picked?.local_dem_paths ?? [],
    local_dem_feather_m: picked?.local_dem_feather_m ?? 80,
    local_ortho_paths: picked?.local_ortho_paths ?? [],
    road_smoothing: picked?.road_smoothing ?? 0,
    road_crown_pct: picked?.road_crown_pct ?? 0,
    ...overrides,
  };
}

export const isBusy = (s: BuildStatus) => s.state === "running" || s.state === "stopping";

/** The build the server runs: its status and log, asked for each second while it runs (one at a time: server.py).
    onProgress: a build's progress or result came (it wins over the selection in the card). onFinished: a build ended. */
export function useBuild(onProgress: () => void, onFinished: (status: BuildStatus) => void) {
  const [status, setStatus] = useState<BuildStatus>({state: "idle"});
  const [log, setLog] = useState("");
  const [ask, setAsk] = useState(0);        // (a new number: ask the server now)

  const received = useEffectEvent((s: BuildStatus) => {
    const was = isBusy(status);
    setStatus(s);
    setLog((s.log ?? []).join("\n"));
    if (isBusy(s) || was) onProgress();
    if (was && !isBusy(s)) onFinished(s);
    return isBusy(s);
  });

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const again = (ms: number) => { timer = setTimeout(() => setAsk(k => k + 1), ms); };
    get<BuildStatus>("/api/status").then(s => {
      if (!alive) return;
      if (!s) again(RETRY_MS);
      else if (received(s)) again(POLL_MS);
    });
    return () => { alive = false; clearTimeout(timer); };
  }, [ask]);

  /** Start a build; the server's refusal, or null. */
  const start = async (url: string, body: unknown) => {
    const r = await post<Pick<BuildStatus, "plan">>(url, body);
    onProgress();
    if (r.error) {
      setStatus({state: "error", error: r.error});
      return r.error;
    }
    setStatus({state: "running", plan: r.plan, progress: null, elapsed: 0});
    setAsk(k => k + 1);
    return null;
  };

  const stop = async () => {
    setStatus(s => ({...s, state: "stopping"}));
    await post("/api/stop");
    setAsk(k => k + 1);
  };

  return {status, log, busy: isBusy(status), start, stop};
}
