import {useState} from "react";
import {post} from "../api";
import {DEM_FEATHER_RANGE, ROAD_CROWN_RANGE, ROAD_SMOOTHING_RANGE, WIDTH_RANGE} from "../hooks/useBuild";
import type {BuildOptions, GroundMode, SatelliteZoom} from "../types";
import styles from "./BuildPanel.module.css";
import {Seg} from "./Seg";

const GROUND_MODES: readonly (readonly [GroundMode, string])[] = [
  ["procedural", "Stylized"],
  ["satellite", "Satellite"],
  ["hybrid", "Hybrid"],
];

const GROUND_MODE_HINTS: Record<GroundMode, string> = {
  procedural: "Classic stylized landcover textures.",
  satellite: "Aerial orthophoto ground with sharp PBR asphalt roads.",
  hybrid: "Satellite macro imagery blended with procedural ground detail.",
};

type ZoomChoice = "auto" | "17" | "18" | "19";
const SATELLITE_ZOOMS: readonly (readonly [ZoomChoice, string])[] = [
  ["auto", "Auto"],
  ["17", "Z17"],
  ["18", "Z18"],
  ["19", "Z19"],
];

/** Filename portion of path across POSIX and Windows separators. Pure. */
export function geoTiffName(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/** Trim, strip surrounding quotes, drop empties, and deduplicate added onto existing GeoTIFF paths. Pure. */
export function mergeGeoTiffPaths(existing: string[], added: string[]): string[] {
  const next = [...existing];
  for (const raw of added) {
    const trimmed = raw.trim().replace(/^(["'])(.*)\1$/, "$2").trim();
    if (trimmed && !next.includes(trimmed)) next.push(trimmed);
  }
  return next;
}

/** Ask the local server to open the OS GeoTIFF file picker for kind ("dem" or "ortho"). */
export async function browseGeoTiff(kind: "dem" | "ortho"): Promise<{paths: string[]; error?: string}> {
  const r = await post<{paths: string[]}>("/api/browse-geotiff", {kind});
  if (r.error) return {paths: [], error: r.error};
  return {paths: Array.isArray(r.paths) ? r.paths : []};
}

function GeoTiffPicker({kind, title, buttonLabel, inputLabel, emptyLabel, paths, disabled, testId, onChange}: {
  kind: "dem" | "ortho";
  title: string;
  buttonLabel: string;
  inputLabel: string;
  emptyLabel: string;
  paths: string[];
  disabled: boolean;
  testId: string;
  onChange: (paths: string[]) => void;
}) {
  const [manual, setManual] = useState("");
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pick = async () => {
    setPicking(true);
    setError(null);
    const res = await browseGeoTiff(kind);
    setPicking(false);
    if (res.error) {
      setError(res.error);
      return;
    }
    if (res.paths.length) onChange(mergeGeoTiffPaths(paths, res.paths));
  };

  const addManual = () => {
    if (!manual.trim()) return;
    setError(null);
    onChange(mergeGeoTiffPaths(paths, [manual]));
    setManual("");
  };

  return (
    <div className={styles.picker} role="group" aria-label={title} data-testid={testId}>
      <div className={styles.pickerHead}>
        <span className={styles.subLabel}>{title}</span>
        <button type="button" className={styles.pickerBtn} disabled={disabled || picking} onClick={() => void pick()}>
          {picking ? "Opening …" : buttonLabel}
        </button>
      </div>
      <div className={styles.manualRow}>
        <input type="text" className={styles.pathInput} value={manual} spellCheck={false}
               aria-label={inputLabel} placeholder="Or enter .tif / .tiff path" disabled={disabled}
               onChange={e => setManual(e.target.value)}
               onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addManual(); } }} />
        <button type="button" className={styles.addBtn} disabled={disabled || !manual.trim()} onClick={addManual}>Add</button>
      </div>
      <div className={styles.geoChips} data-testid={`${testId}-chips`}>
        {paths.length === 0 ? <span className={styles.emptyChips}>{emptyLabel}</span>
          : paths.map(path => {
              const name = geoTiffName(path);
              return (
                <span key={path} className={styles.chip} title={path}>
                  <span className={styles.chipName}>{name}</span>
                  <button type="button" className={styles.chipRemove} disabled={disabled}
                          aria-label={`Remove ${name}`} title={`Remove ${path}`}
                          onClick={() => onChange(paths.filter(p => p !== path))}>×</button>
                </span>
              );
            })}
      </div>
      <p className={`${styles.geoNote} ${error ? styles.geoError : ""}`} aria-live="polite">{error || " "}</p>
    </div>
  );
}

/** Generator settings for a new track or a rebuild. */
export function BuildPanel({options, onOptions, corridor, disabled}: {
  options: BuildOptions; onOptions: (options: Partial<BuildOptions>) => void; disabled: boolean;
  corridor?: {width: number; onWidth: (width: number) => void};
}) {
  const {
    terrain_cell_m: terrainCell, parked_cars: parkedCars, tree_spacing_m: treeSpacing, ground_quality: groundQuality,
    auto_stitch: autoStitch, generate_ai_line: generateAiLine, ground_mode: groundMode, satellite_zoom: satelliteZoom,
    local_dem_paths: localDemPaths, local_dem_feather_m: localDemFeatherM, local_ortho_paths: localOrthoPaths,
    road_smoothing: roadSmoothing, road_crown_pct: roadCrownPct,
  } = options;
  const satDisabled = disabled || groundMode === "procedural";
  const smoothPct = Math.round((roadSmoothing * 100) / ROAD_SMOOTHING_RANGE[2]) * ROAD_SMOOTHING_RANGE[2];

  return (
    <section className={styles.panel} data-testid="build-options" aria-labelledby="build-options-title">
      <h2 id="build-options-title" data-testid="build-options-title" className={styles.title}>Build options</h2>

      <div className={styles.section} role="group" aria-labelledby="ground-mode-label" data-testid="ground-mode-group">
        <b id="ground-mode-label" className={styles.label}>Ground texture mode</b>
        <Seg choices={GROUND_MODES} value={groundMode} disabled={disabled}
             onChoose={mode => onOptions({ground_mode: mode})} />
        <p className={styles.modeHint} data-testid="ground-mode-hint">{GROUND_MODE_HINTS[groundMode]}</p>

        <div className={`${styles.subSection} ${groundMode === "procedural" ? styles.inactive : ""}`} data-testid="satellite-settings">
          <div className={styles.zoomField} role="group" aria-label="Satellite zoom">
            <div className={styles.subHead}>
              <span className={styles.subLabel}>Satellite zoom</span>
              <span className={styles.valNote}>{groundMode === "procedural" ? "Aerial modes only" : satelliteZoom === "auto" ? "Auto (Z17–Z18)" : `Zoom ${satelliteZoom}`}</span>
            </div>
            <Seg choices={SATELLITE_ZOOMS} value={String(satelliteZoom) as ZoomChoice} disabled={satDisabled}
                 onChoose={z => onOptions({satellite_zoom: z === "auto" ? "auto" : (Number(z) as SatelliteZoom)})} />
          </div>
          <GeoTiffPicker
            kind="ortho"
            title="Local orthophoto GeoTIFF"
            buttonLabel="Add ortho GeoTIFF …"
            inputLabel="Orthophoto GeoTIFF path"
            emptyLabel="No orthophotos attached (using ESRI / custom imagery)"
            paths={localOrthoPaths}
            disabled={satDisabled}
            testId="local-ortho-picker"
            onChange={paths => onOptions({local_ortho_paths: paths})}
          />
        </div>
      </div>

      <div className={styles.section} data-testid="local-dem-settings">
        <GeoTiffPicker
          kind="dem"
          title="Local LiDAR DEM"
          buttonLabel="Add DEM GeoTIFF …"
          inputLabel="LiDAR DEM GeoTIFF path"
          emptyLabel="No DEM GeoTIFFs attached (using global elevation)"
          paths={localDemPaths}
          disabled={disabled}
          testId="local-dem-picker"
          onChange={paths => onOptions({local_dem_paths: paths})}
        />
        <div className={`${styles.sliderBlock} ${localDemPaths.length === 0 ? styles.inactive : ""}`}>
          <div className="label-row">
            <span>Edge feathering</span>
            <span className="val" data-testid="dem-feather-value">{localDemFeatherM} m</span>
          </div>
          <input type="range" min={DEM_FEATHER_RANGE[0]} max={DEM_FEATHER_RANGE[1]} step={DEM_FEATHER_RANGE[2]}
                 value={localDemFeatherM} disabled={disabled || localDemPaths.length === 0}
                 aria-label="DEM edge feathering" data-testid="dem-feather-slider"
                 onChange={e => onOptions({local_dem_feather_m: +e.target.value})} />
          <p className={styles.featherHint}>
            {localDemPaths.length === 0
              ? "Attach a DEM GeoTIFF to adjust boundary feathering."
              : "Smooth C² transition width into global elevation."}
          </p>
        </div>
      </div>

      <div className={styles.section} data-testid="road-grading-settings">
        <div className={styles.sliderBlock}>
          <div className="label-row">
            <span>Road smoothing</span>
            <span className="val" data-testid="road-smoothing-value">
              {smoothPct === 0 ? "0% (Off)" : smoothPct === 100 ? "100% (High)" : `${smoothPct}%`}
            </span>
          </div>
          <input type="range" min={ROAD_SMOOTHING_RANGE[0]} max={ROAD_SMOOTHING_RANGE[1]} step={ROAD_SMOOTHING_RANGE[2]}
                 value={smoothPct} disabled={disabled} aria-label="Road smoothing" data-testid="road-smoothing-slider"
                 onChange={e => onOptions({road_smoothing: Number(e.target.value) / 100})} />
        </div>
        <div className={styles.sliderBlock}>
          <div className="label-row">
            <span>Road crown</span>
            <span className="val" data-testid="road-crown-value">{roadCrownPct.toFixed(1)}%</span>
          </div>
          <input type="range" min={ROAD_CROWN_RANGE[0]} max={ROAD_CROWN_RANGE[1]} step={ROAD_CROWN_RANGE[2]}
                 value={roadCrownPct} disabled={disabled} aria-label="Road crown" data-testid="road-crown-slider"
                 onChange={e => onOptions({road_crown_pct: +e.target.value})} />
        </div>
      </div>

      <div className={`${styles.row} ${styles.section}`}>
        <div><b className={styles.label}>Terrain grid</b><span id="terrain-grid-hint" className={styles.detail}>
          {terrainCell === 2 ? "Standard mesh, smaller files" : "Finer mesh, larger files"}</span></div>
        <div className={styles.choice}>
          <span className={terrainCell === 2 ? styles.active : ""}>2 m</span>
          <button type="button" role="switch" aria-label="1 m terrain grid" aria-checked={terrainCell === 1}
                  aria-describedby="terrain-grid-hint" disabled={disabled} className={styles.toggle}
                  onClick={() => onOptions({terrain_cell_m: terrainCell === 1 ? 2 : 1})}><span /></button>
          <span className={terrainCell === 1 ? styles.active : ""}>1 m</span>
        </div>
      </div>
      <div className={`${styles.row} ${styles.quality}`}>
        <div><b className={styles.label}>Ground textures</b><span id="ground-quality-hint" className={styles.detail}>
          {groundQuality === "sd" ? "Standard textures, smaller files" : "Sharper ground, roads, paths and verges; more texture memory"}</span></div>
        <div className={styles.choice}>
          <span className={groundQuality === "sd" ? styles.active : ""}>SD</span>
          <button type="button" role="switch" aria-label="HD ground textures" aria-checked={groundQuality === "hd"}
                  aria-describedby="ground-quality-hint" disabled={disabled} className={styles.toggle}
                  onClick={() => onOptions({ground_quality: groundQuality === "sd" ? "hd" : "sd"})}><span /></button>
          <span className={groundQuality === "hd" ? styles.active : ""}>HD</span>
        </div>
      </div>
      <div className={`${styles.row} ${styles.cars}`}>
        <b className={styles.label}>Parked cars</b>
        <div className={styles.choice}>
          <span className={!parkedCars ? styles.active : ""}>Off</span>
          <button type="button" role="switch" aria-label="Parked cars" aria-checked={parkedCars}
                  disabled={disabled} className={styles.toggle} onClick={() => onOptions({parked_cars: !parkedCars})}><span /></button>
          <span className={parkedCars ? styles.active : ""}>On</span>
        </div>
      </div>
      <div className={`${styles.row} ${styles.sidewalks}`}>
        <div><b className={styles.label}>Infer missing sidewalks</b><span id="sidewalk-hint" className={styles.detail}>
          Add sidewalks on likely town streets where the map gives no sidewalk information.</span></div>
        <div className={styles.choice}>
          <span className={!options.infer_sidewalks ? styles.active : ""}>Off</span>
          <button type="button" role="switch" aria-label="Infer missing sidewalks" aria-checked={options.infer_sidewalks}
                  aria-describedby="sidewalk-hint" disabled={disabled} className={styles.toggle}
                  onClick={() => onOptions({infer_sidewalks: !options.infer_sidewalks})}><span /></button>
          <span className={options.infer_sidewalks ? styles.active : ""}>On</span>
        </div>
      </div>
      <div className={`${styles.row} ${styles.stitch}`}>
        <div><b className={styles.label}>Auto-Stitch</b><span id="auto-stitch-hint" className={styles.detail}>
          Experimental. Smooths bridge and tunnel joins.</span></div>
        <div className={styles.choice}>
          <span className={!autoStitch ? styles.active : ""}>Off</span>
          <button type="button" role="switch" aria-label="Auto-Stitch" aria-checked={autoStitch} aria-describedby="auto-stitch-hint"
                  disabled={disabled} className={styles.toggle} onClick={() => onOptions({auto_stitch: !autoStitch})}><span /></button>
          <span className={autoStitch ? styles.active : ""}>On</span>
        </div>
      </div>
      {corridor && <div className={`${styles.row} ${styles.aiLine}`}>
        <div><b className={styles.label}>AI line</b><span id="ai-line-hint" className={styles.detail}>
          Generate AI line now or later in the Editor.</span></div>
        <div className={styles.choice}>
          <span className={!generateAiLine ? styles.active : ""}>Off</span>
          <button type="button" role="switch" aria-label="AI line" aria-checked={generateAiLine} aria-describedby="ai-line-hint"
                  disabled={disabled} className={styles.toggle} onClick={() => onOptions({generate_ai_line: !generateAiLine})}><span /></button>
          <span className={generateAiLine ? styles.active : ""}>On</span>
        </div>
      </div>}
      {corridor && <div className={styles.corridor}>
        <div className="label-row"><span>Corridor each side</span><span className="val" data-testid="build-corridor-value">±{corridor.width} m</span></div>
        <input type="range" min={WIDTH_RANGE[0]} max={WIDTH_RANGE[1]} step={WIDTH_RANGE[2]} value={corridor.width}
               disabled={disabled} data-testid="build-corridor" aria-label="Corridor each side" onChange={e => corridor.onWidth(+e.target.value)} />
        <p className="small muted">The strip beside the road that is built in full.</p>
      </div>}
      <div className={styles.trees}>
        <div className="label-row"><span>Minimum trunk spacing</span><span className="val">{treeSpacing === 0 ? "Original" : `Min. ${treeSpacing} m`}</span></div>
        <input type="range" min={0} max={20} step={.5} value={treeSpacing} disabled={disabled}
               aria-label="Build tree minimum spacing" onChange={e => onOptions({tree_spacing_m: +e.target.value})} />
        <p className={styles.note}>Removed trees cannot be restored in the Editor.</p>
      </div>
    </section>
  );
}
