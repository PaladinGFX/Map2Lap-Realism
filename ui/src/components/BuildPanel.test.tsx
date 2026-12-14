import {afterEach, expect, test} from "bun:test";
import {renderToStaticMarkup} from "react-dom/server";
import {BuildPanel, browseGeoTiff, geoTiffName, mergeGeoTiffPaths} from "./BuildPanel";
import {SatelliteSettings} from "./SettingsDialog";
import {buildOptionRows} from "../format";
import {codeOptionsOf, NEW_TRACK_OPTIONS, optionsFromCode, trackBuildOptions} from "../hooks/useBuild";
import type {BuildOptions, Settings, SettingsPatch} from "../types";

const tagFor = (html: string, label: string) =>
  html.match(new RegExp(`<[^>]*aria-label="${label}"[^>]*>`))?.[0] ?? "";

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

const baseOptions: BuildOptions = {...NEW_TRACK_OPTIONS};

const baseSettings: Settings = {
  ac_path: "/ac",
  ac_ok: true,
  clean: false,
  cores: 75,
  cache_gb: 20,
  car: null,
  debug_app: false,
  weather_effects: true,
  threads: 8,
  version: "0.4.0",
  satellite_provider: "esri",
  satellite_url: null,
  satellite_api_key_set: false,
};

test("new track defaults enable Hybrid mode, Auto zoom, 50% road smoothing, and 1.5% crown", () => {
  expect(NEW_TRACK_OPTIONS).toEqual({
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
  });
});

test("BuildPanel renders Ground Texture Mode Seg, satellite zoom, and Local Orthophoto controls", () => {
  const html = renderToStaticMarkup(
    <BuildPanel options={baseOptions} onOptions={() => {}} disabled={false} corridor={{width: 100, onWidth: () => {}}} />,
  );
  expect(html).toContain("Ground texture mode");
  expect(html).toContain(">Stylized<");
  expect(html).toContain(">Satellite<");
  expect(html).toContain(">Hybrid<");
  expect(html).toContain('aria-pressed="true">Hybrid<');

  expect(html).toContain("Satellite zoom");
  for (const label of ["Auto", "Z17", "Z18", "Z19"]) expect(html).toContain(`>${label}<`);
  expect(html).toContain('aria-pressed="true">Auto<');

  expect(html).toContain("Add ortho GeoTIFF");
  expect(html).toContain('aria-label="Orthophoto GeoTIFF path"');

  const procedural = renderToStaticMarkup(
    <BuildPanel options={{...baseOptions, ground_mode: "procedural", satellite_zoom: 18}} onOptions={() => {}} disabled={false} />,
  );
  expect(procedural).toContain('aria-pressed="true">Stylized<');
  expect(procedural).toContain('aria-label="Orthophoto GeoTIFF path"');
  expect(tagFor(procedural, "Orthophoto GeoTIFF path")).toContain('disabled=""');
});

test("BuildPanel renders Local LiDAR DEM GeoTIFF chips, manual fallback, and Edge Feathering slider", () => {
  const withoutDem = renderToStaticMarkup(
    <BuildPanel options={baseOptions} onOptions={() => {}} disabled={false} />,
  );
  expect(withoutDem).toContain("Add DEM GeoTIFF");
  expect(withoutDem).toContain('aria-label="LiDAR DEM GeoTIFF path"');
  expect(withoutDem).toContain("Edge feathering");
  expect(withoutDem).toContain("80 m");
  expect(tagFor(withoutDem, "DEM edge feathering")).toContain('disabled=""');

  const withFiles = renderToStaticMarkup(
    <BuildPanel
      options={{
        ...baseOptions,
        local_dem_paths: ["/data/lidar_west.tif", "C:\\lidar\\east.tiff"],
        local_dem_feather_m: 120,
        local_ortho_paths: ["/ortho/valley.tif"],
      }}
      onOptions={() => {}}
      disabled={false}
    />,
  );
  expect(withFiles).toContain("lidar_west.tif");
  expect(withFiles).toContain("east.tiff");
  expect(withFiles).toContain("valley.tif");
  expect(withFiles).toContain('aria-label="Remove lidar_west.tif"');
  expect(withFiles).toContain('aria-label="Remove east.tiff"');
  expect(withFiles).toContain('aria-label="Remove valley.tif"');
  expect(withFiles).toContain("120 m");
  expect(tagFor(withFiles, "DEM edge feathering")).not.toContain('disabled=""');
});

test("BuildPanel renders Road Smoothing (0%-100%) and Road Crown (0.0%-2.0%) sliders", () => {
  const html = renderToStaticMarkup(
    <BuildPanel options={{...baseOptions, road_smoothing: 0.65, road_crown_pct: 1.5}} onOptions={() => {}} disabled={false} />,
  );
  expect(html).toContain("Road smoothing");
  expect(html).toContain("65%");
  const smoothTag = tagFor(html, "Road smoothing");
  expect(smoothTag).toContain('min="0" max="100" step="5"');
  expect(smoothTag).toContain('value="65"');

  expect(html).toContain("Road crown");
  expect(html).toContain("1.5%");
  const crownTag = tagFor(html, "Road crown");
  expect(crownTag).toContain('min="0" max="2" step="0.5"');
  expect(crownTag).toContain('value="1.5"');
});

test("browseGeoTiff posts { kind } to /api/browse-geotiff and surfaces 409 errors", async () => {
  const calls: {url: string; body: unknown}[] = [];
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    calls.push({url, body: init?.body ? JSON.parse(String(init.body)) : null});
    if (calls.length === 1) return new Response(JSON.stringify({paths: ["/tmp/a.tif", "/tmp/b.tiff"]}), {status: 200});
    return new Response(JSON.stringify({error: "No file dialog available"}), {status: 409});
  }) as unknown as typeof fetch;

  const ok = await browseGeoTiff("dem");
  expect(ok).toEqual({paths: ["/tmp/a.tif", "/tmp/b.tiff"]});
  expect(calls[0]).toEqual({url: "/api/browse-geotiff", body: {kind: "dem"}});

  const denied = await browseGeoTiff("ortho");
  expect(denied).toEqual({paths: [], error: "No file dialog available"});
  expect(calls[1]).toEqual({url: "/api/browse-geotiff", body: {kind: "ortho"}});
});

test("GeoTIFF path helpers deduplicate, strip quotes, and extract basenames across OS separators", () => {
  expect(mergeGeoTiffPaths(["/a/one.tif"], [' "/a/one.tif" ', "'C:\\tiles\\two.tiff'", ""])).toEqual([
    "/a/one.tif",
    "C:\\tiles\\two.tiff",
  ]);
  expect(geoTiffName("C:\\lidar\\north.tiff")).toBe("north.tiff");
  expect(geoTiffName("/mnt/ortho/tile.tif")).toBe("tile.tif");
});

test("track code and restored track helpers keep build options in sync without leaking local paths", () => {
  const withPaths: BuildOptions = {
    ...baseOptions,
    ground_mode: "satellite",
    satellite_zoom: 19,
    local_dem_paths: ["/secret/home/user/dem.tif"],
    local_ortho_paths: ["/secret/home/user/ortho.tif"],
    road_smoothing: 0.75,
    road_crown_pct: 2.0,
  };
  const portable = codeOptionsOf(withPaths);
  expect(portable).not.toHaveProperty("local_dem_paths");
  expect(portable).not.toHaveProperty("local_ortho_paths");
  expect(portable).toMatchObject({ground_mode: "satellite", satellite_zoom: 19, road_smoothing: 0.75, road_crown_pct: 2.0});

  const restoredLegacy = optionsFromCode({title: "Legacy", terrain_cell_m: 1});
  expect(restoredLegacy.ground_mode).toBe("procedural");
  expect(restoredLegacy.road_smoothing).toBe(0);
  expect(restoredLegacy.road_crown_pct).toBe(0);
  expect(restoredLegacy.local_dem_paths).toEqual([]);

  const restoredTrack = trackBuildOptions(
    {
      name: "track",
      title: "Track",
      kn5_bytes: 100,
      build_files: true,
      outdated: false,
      current_copy: null,
      area: null,
      area_m: null,
      length_m: 100,
      width: 100,
      tiles: 1,
      built: 1,
      line: null,
      points: [],
      ground_mode: "satellite",
      satellite_zoom: 18,
      local_dem_paths: ["/dem.tif"],
      local_dem_feather_m: 110,
      road_smoothing: 0.4,
      road_crown_pct: 1.0,
    },
    {road_smoothing: 0.8},
  );
  expect(restoredTrack).toMatchObject({
    ground_mode: "satellite",
    satellite_zoom: 18,
    local_dem_paths: ["/dem.tif"],
    local_dem_feather_m: 110,
    road_smoothing: 0.8,
    road_crown_pct: 1.0,
  });
});

test("SatelliteSettings renders ESRI vs Custom provider, URL template, masked API key unset by default, and Clear button", () => {
  const saveCalls: SettingsPatch[] = [];
  const esriHtml = renderToStaticMarkup(
    <SatelliteSettings settings={baseSettings} revision={1} onSave={async v => { saveCalls.push(v); return null; }} />,
  );
  expect(esriHtml).toContain("Satellite Imagery");
  expect(esriHtml).toContain("ESRI World Imagery (Default)");
  expect(esriHtml).toContain("Custom XYZ / WMTS / Mapbox");
  expect(esriHtml).toContain('aria-label="Custom tile URL template"');
  expect(esriHtml).toContain('type="password"');
  expect(esriHtml).toContain('aria-label="Satellite API key"');
  expect(esriHtml).toContain('value=""');
  expect(esriHtml).toMatch(/>Clear<\/button>/);
  expect(esriHtml).toMatch(/aria-label="Custom tile URL template"[^>]*disabled=""/);
  expect(esriHtml).toMatch(/<button[^>]*disabled=""[^>]*>Clear<\/button>/);

  const customWithKey = renderToStaticMarkup(
    <SatelliteSettings
      settings={{
        ...baseSettings,
        satellite_provider: "custom",
        satellite_url: "https://tiles.example.org/{z}/{x}/{y}.png?token={apikey}",
        satellite_api_key_set: true,
      }}
      revision={2}
      onSave={async () => null}
    />,
  );
  expect(customWithKey).toContain("https://tiles.example.org/{z}/{x}/{y}.png?token={apikey}");
  expect(customWithKey).not.toMatch(/aria-label="Custom tile URL template"[^>]*disabled=""/);
  expect(customWithKey).toContain('value=""');
  expect(customWithKey).not.toMatch(/<button[^>]*disabled=""[^>]*>Clear<\/button>/);
  expect(customWithKey).toContain("saved locally");
  expect(saveCalls).toEqual([]);
});

test("buildOptionRows preserves legacy 8 rows and appends active realism options", () => {
  expect(buildOptionRows({
    terrain_cell_m: 1,
    ground_quality: "hd",
    infer_sidewalks: false,
    parked_cars: false,
    auto_stitch: true,
    generate_ai_line: false,
    tree_spacing_m: 6.5,
  })).toEqual([
    ["Terrain grid", "1 m"],
    ["Ground textures", "HD"],
    ["Infer missing sidewalks", "Off"],
    ["Parked cars", "Off"],
    ["Auto-Stitch", "On"],
    ["AI line", "Off"],
    ["Tree spacing", "Min. 6.5 m"],
  ]);

  expect(buildOptionRows({
    ...baseOptions,
    satellite_zoom: 18,
    local_ortho_paths: ["/o.tif"],
    local_dem_paths: ["/d.tif"],
    local_dem_feather_m: 100,
  })).toContainEqual(["Ground mode", "Hybrid"]);
});
