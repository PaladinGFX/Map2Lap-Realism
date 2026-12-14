# Map2Lap Realism Upgrades — Implementation Plan (`PLAN.md`)

## Locked-In Design Decisions (from Phase 1 Clarifications)
1. **Satellite Imagery Strategy (Choice 1):**
   - Zero-config global default: **ESRI World Imagery** (`server.arcgisonline.com/.../World_Imagery/MapServer/tile/{z}/{y}/{x}`, Z17–Z19) with automatic per-tile fallback to Map2Lap's existing **EOX Sentinel-2 Cloudless** (`eox2023` -> `eox2016`).
   - Optional user-configured custom XYZ / WMTS / Mapbox URL template + API key stored exclusively in local `settings.json` (never emitted into track codes, `map2lap.json`, build logs, or git).
   - Optional **local GeoTIFF orthophoto overlays** (`.tif`/`.tiff`) taking highest priority wherever valid pixels exist, with automatic CRS reprojection and feathered edge blending.
   - Three ground rendering modes selectable in CLI, build config, and UI: **Stylized Procedural** (`procedural`, legacy default for regression parity), **Satellite Orthophoto** (`satellite`), and **Hybrid** (`hybrid`: satellite macro orthophoto + procedural close-up micro-detail & normals).
2. **LiDAR Input Scope (Choice 1):**
   - Local **GeoTIFF DEM rasters** (`.tif`/`.tiff`) only (one or more files, priority-stacked, NoData-aware, auto CRS reprojection and meter/foot vertical unit handling, configurable 50 m–150 m boundary feathering into Mapterhorn/AWS global DEM). Raw `.las`/`.laz` point clouds remain out of scope for this milestone while keeping the local raster interface extensible.
3. **Road Cross-Section & Smoothing Behavior (Choice 1):**
   - Root-cause implementation in `native/earthfast` (Rust) + `engine/grading/`:
     - Longitudinal curvature- and grade-aware **cubic Savitzky-Golay + C¹ cubic Hermite spline** road profiles (eliminating 4 m segment kinks and 30 m DEM staircase steps while preserving real crests/compressions and strictly anchoring bridge abutments, tunnel portals, and junction height pins).
     - Auto-leveled carriageway suppressing coarse-DEM lateral jitter, optional subtle parabolic road crown (0–2%, 0% on `UNGRADED` raceways and smoothly faded to 0% at bridge/tunnel end rows and banked curves), plus LiDAR-aware smoothed curve banking across major/secondary/tertiary roads when high-res DEM/GeoTIFF data is active.
     - **C² quintic smootherstep** hillside roadside skirts with extended slope-run transitions on steep embankments (preserving retaining walls and multi-level switchback separation).

---

## Baseline Environment & Phase 2 Step 0 (Devbox Bootstrap)
This remote devbox runs **Ubuntu 24.04 (`x86_64-unknown-linux-gnu`)** with Python `3.12.16` (pyenv), `cargo`/`rustc 1.100.0`, `clang`, and `bun 1.2.14`. Before spawning build lanes:
1. Create `.venv` (`python3 -m venv .venv`) and install runtime + geospatial dependencies:
   - Existing `requirements.txt` packages (`numpy`, `pillow`, `etcpak`, `duckdb`, `fsspec`, `certifi`, `truststore`; note `numpy==2.5.4` targets Python 3.14 — on this Linux 3.12 devbox install matching compatible wheels in `.venv` while keeping `requirements.txt` pinned cleanly for Windows Python 3.14 + Linux wheels).
   - **New dependencies:** `rasterio` and `pyproj` (both ship self-contained binary wheels on Windows and Linux with bundled GDAL/PROJ data; no external system GDAL install required for end users). Also add a pure-Python/Pillow fallback via `engine/cog.py` for standard EPSG:4326/3857/UTM GeoTIFFs if `rasterio` is unavailable.
2. Run `.venv/bin/python tools/check.py --fast` to confirm a green baseline across all 316 test files.
3. Run `cd ui && bun install --frozen-lockfile && bun run check` to confirm a green UI baseline.
4. Update `tools/build_native.py` so running it on Linux natively builds and verifies `engine/earthfast.abi3.so` (with `--remap-path-prefix=$HOME=~` and `--locked`), while keeping Windows `.pyd` + WSL `.abi3.so` support intact. *(Note: `x86_64-pc-windows-gnu` / MinGW is not preinstalled in this Linux devbox; we will keep `Cargo.lock` free of `windows-link` raw-dylib crates per `docs/rust.md` and either cross-compile `.pyd` if `mingw-w64` + Rust Windows target are installed or document the single `python tools\build_native.py --linux` rebuild command for Windows.)*

---

## Architecture & Invariants

### Map2Lap & Assetto Corsa Constraints Enforced Everywhere
- **Package part order (`engine/tests/test_part_order.py`):** Every change in `engine/grading/` and `engine/roads/` obeys the single top-to-bottom import order in `__init__.py` and places constants in the lowest reader or `settings.py`/`style.py`.
- **AC1 physics & mesh limits:** Preserve exact object prefixes (`1ROAD_`, `1GRAVEL_`, `1GRASS_`, `1KERB_`, `1WALL_`, `nocol_`), keep `WALL` undefined in `surfaces.ini`, and enforce `< 65,535` vertices per mesh (`MAX_VERTS = 65000`).
- **CSP Ground Shader Architecture (`ksMultilayer_objsp_nm4`):**
  - Terrain tiles remain 256 m × 256 m world-phased chunks (`2048 px` SD / `4096 px` HD, BC7 on road tiles / BC1 elsewhere, guard ring `UV_GUARD = 32/2048`, `UV_SCALE = 1 - 2 * UV_GUARD`) with zero seams and bounded VRAM.
  - In `satellite` and `hybrid` modes, `txDiffuse` holds the world-phased georeferenced satellite/orthophoto tile (with subtle neutral/macro-wear asphalt inside road footprints and a feathered roadside verge transition), while `ksMultilayer_objsp_nm4` blends:
    - **Channel R:** High-detail 512 px tiled PBR asphalt/road diffuse + tangent-space normal + gloss alpha (4 m world repeat) strictly on drivable road masks (`1ROAD_` stays razor sharp in VR/monitor).
    - **Channel G:** Tiled PBR gravel/shoulder verge diffuse + normal (4 m repeat) across the feathered roadside verge and `1GRAVEL_` surfaces.
    - **Channel B:** In `hybrid` mode, neutral-mean procedural terrain micro-detail + normal map (8 m repeat) modulating the satellite macro color; in pure `satellite` mode, flat white/neutral.
    - **Channel A:** Neutral white + flat normal for remaining areas (e.g., water beds, markings).
  - Standalone bridge/tunnel decks (`1ROAD_deck_`) and kerbs (`1KERB_`) retain their matching tiled PBR asphalt and kerbstone materials.
  - Distant terrain (`src/scenery/farview.py`, `nocol_far_*`) uses coarse satellite tiles (Z12–Z15) in `satellite`/`hybrid` modes so horizon mountains match the corridor.
- **Cache & Revisit Key Safety:**
  - All new build switches use `BNE_*` env vars (`BNE_GROUND_MODE`, `BNE_SAT_ZOOM`, `BNE_ROAD_SMOOTH`, `BNE_ROAD_CROWN`, `BNE_LOCAL_DEM_SIG`, `BNE_LOCAL_DEM_FEATHER_M`, `BNE_LOCAL_ORTHO_SIG`) so `engine/revisit.py:code_key()` automatically invalidates cached plans when elevation or grading parameters change.
  - `engine/dem.py` bypasses the shared global decoded `.npy` mirror (`_mirror_get`/`_mirror_put`) for any tile overlapping active local GeoTIFF bounds, preventing local LiDAR from polluting the global cache.
  - Satellite tile cache lives under `cache/satellite/` and is tracked/trimmed/cleared by `src/app/mapcache.py`.
- **Privacy & Security:**
  - `satellite_url` and `satellite_api_key` live ONLY in local `settings.json` (gitignored), are never serialized into `trackcode.py` or `data/map2lap.json`, and are redacted from build logs.
  - Built native binaries strip builder home paths (`--remap-path-prefix`) and fail `names_user` checks if any local username leaks.

---

## Non-Overlapping Subagent Lanes & Exact File Changes

### Lane A — Rust Grading & Roadside Stitching (`native/` + `engine/grading/` + `engine/roads/`)
**Strict ownership:** `native/earthfast/`, `engine/grading/`, `engine/roads/`, `engine/tests/test_road_smoothing.py`.

1. **`native/earthfast/src/roadsmooth.rs` (NEW):**
   - `smooth_profile_spline(z, step, strength, max_vcurv, max_grade, anchor_start, anchor_end, anchor_mask)`:
     - Stage 1: Cubic Savitzky-Golay filter (window scaled by `strength` and road class) that suppresses DEM staircase steps while preserving quadratic crests and compressions.
     - Stage 2: Curvature (`|d²z/ds²| <= max_vcurv`) and grade-change smoother with exact pin preservation at anchored indices (bridge abutments, tunnel portals, junction pins).
   - `hermite_tangents(xy, z)`: Fritsch-Carlson / Catmull-Rom monotone longitudinal slopes (`dz/ds`) per plan vertex so segments join C¹-smoothly without overshoot.
   - Embedded Rust unit tests (`#[cfg(test)]`) verifying jerk reduction on synthetic staircase profiles, crest preservation, and exact endpoint anchoring.
2. **`native/earthfast/src/lib.rs`:**
   - Declare `mod roadsmooth;` and export `smooth_profile_spline`, `hermite_tangents`.
   - Extend `grade_points` with backward-compatible optional parameters (all defaulting to existing behavior):
     - `ga: Option<PyReadonlyArray1<f64>> = None`, `gb: Option<PyReadonlyArray1<f64>> = None`: when provided, evaluate exact C¹ cubic Hermite elevation along each segment instead of linear `za + (zb - za) * t`.
     - `crown: Option<PyReadonlyArray1<f64>> = None`: per-segment parabolic carriageway crown slope (m/m), applied smoothly across `[-rh[s], +rh[s]]` as `crown_h * (1 - (off / rh)^2)` and smoothly suppressed on banked curves / bridge & tunnel end rows.
     - `skirt_c2: bool = false`: when `true`, use C² quintic smootherstep `u^3 * (u * (6u - 15) + 10)` for non-walled roadside embankment transitions (`d > hs`), eliminating sharp normal folds and jagged hillside triangles.
   - Bump `VERSION` `137 -> 138` and add feature constants `AC_EXPORT_SPLINE_GRADE = 1`, `AC_EXPORT_CROWN = 1`.
3. **`engine/grading/settings.py`:**
   - Add `ROAD_SMOOTH = float(os.environ.get("BNE_ROAD_SMOOTH", "0.0"))` (clamped `0.0..1.0`, default `0.0` so existing unit tests and `measure.py` baselines stay unchanged unless enabled).
   - Add `ROAD_CROWN_PCT = float(os.environ.get("BNE_ROAD_CROWN", "0.0"))` (`0.0..3.0`%).
   - Add smoothing/skirt tuning constants (`SKIRT_T_MAX_SMOOTH = 22.0`, `SKIRT_SLOPE_RUN_SMOOTH = 2.8`, `SMOOTH_VCURV_BASE`, `SMOOTH_BANK_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary")`) with physical rationale comments.
4. **`engine/grading/profiles.py`:**
   - Add `tangents` and `crown` slots on `Plan` (propagated in `mapped_plan` and `trim_plan`).
   - In `plan_roads` / `_plan`:
     - When `ROAD_SMOOTH > 0`, run `fast._ef.smooth_profile_spline` after `median_profile` with `anchor_start`/`anchor_end` set for bridge abutments, solved tunnel portals, and junction pins, and compute `plan.tangents = fast._ef.hermite_tangents(xk, zk)`.
     - Extend `_lidar_banks` to include `SMOOTH_BANK_CLASSES` when `fine=True` and `ROAD_SMOOTH > 0` (keeping `BANK_LIDAR_RMS_M` rejection so noisy DEMs never tilt the road).
     - Compute per-vertex `plan.crown` (0 on `UNGRADED` raceways, faded linearly to 0 as `|bank|` rises and over `ABUT_NEAR_M` approaching any bridge abutment or tunnel portal so `EndRow` joins remain flush).
5. **`engine/grading/points.py` & `engine/grading/__init__.py`:**
   - Pack `ga`, `gb`, `crown` in `PlanPack` (with zero tangents/crown on `_past_segments` continuation matching end grade) and pass `ga`, `gb`, `crown`, `skirt_c2=bool(ROAD_SMOOTH > 0)`, and scaled `t_max` / `slope_run` into `fast._ef.grade_points` after checking `AC_EXPORT_SPLINE_GRADE` / `AC_EXPORT_CROWN`.
   - Re-export new settings in `engine/grading/__init__.py` preserving `test_part_order.py` order.
6. **`engine/tests/test_road_smoothing.py` (NEW — TDD):**
   - Synthetic 30 m DEM staircase test proving significant reduction in max vertical jerk (`|d³z/ds³|`) and vertical acceleration (`|d²z/ds²|`) with `ROAD_SMOOTH > 0` vs. baseline.
   - Crest/compression preservation test (parabolic hill crest stays intact, not flattened).
   - Anchor invariance test (bridge abutment & tunnel portal endpoints remain exact to `< 1 mm`).
   - Parabolic crown cross-section test (center elevated over edges, zero at `UNGRADED` raceways and `EndRow` joins, suppressed on banked curves).
   - C² roadside skirt continuity test on steep 40° hillside (verifying smooth second derivative and bounded roadside triangle slope).

---

### Lane B — Satellite Orthophoto Pipeline, Local GeoTIFF DEM & Backend Wiring (`src/` + `engine/dem.py`, `engine/localdem.py`, `engine/netfetch.py`)
**Strict ownership:** `engine/localdem.py`, `engine/dem.py`, `engine/netfetch.py`, `src/scenery/satellite.py`, `src/scenery/roadtex.py`, `src/scenery/ground.py`, `src/scenery/farview.py`, `src/track/groundmaterial.py`, `src/track/groundquality.py`, `src/track/obj_to_kn5.py`, `src/app/buildoptions.py`, `src/app/trackcode.py`, `src/app/settings.py`, `src/app/system.py`, `src/app/mapcache.py`, `src/generator.py`, `src/server.py`, `engine/tests/test_local_dem.py`, `engine/tests/test_satellite_ground.py`, `engine/tests/test_buildoptions_realism.py`.

1. **Local GeoTIFF DEM (`engine/localdem.py` NEW + `engine/dem.py`):**
   - `LocalDem(paths, feather_m=80.0, units="auto")`:
     - Opens one or more local `.tif`/`.tiff` rasters via `rasterio` + `pyproj` (with `cog.py` fallback for standard EPSG:4326/3857/UTM rasters), validates CRS, resolves vertical scale factor (`meters=1.0`, `feet=0.3048`, `us_survey_feet=1200/3937` from CRS/WKT or explicit override), extracts NoData masks and WGS84 bounds.
     - Windowed bilinear sampling for arbitrary `(lat, lon)` arrays: reprojects WGS84 -> raster CRS via cached `pyproj.Transformer`, reads only the overlapping pixel window (+2 px margin), masks NoData/out-of-bounds pixels, and stacks multiple rasters in priority order.
     - Computes exact boundary distance inward from invalid/outer edges and returns `(z_blended, blend_weight)` using C² quintic feathering over `feather_m` (`0..500 m`) into fallback global elevations.
     - `covers_box(s, w, n, e)` for O(1) tile rejection and `fingerprint(paths, feather_m, units)` for `BNE_LOCAL_DEM_SIG`.
   - Hook into `engine/dem.py`:
     - Initialize `self.local_dem` when `BNE_LOCAL_DEM_PATHS` is set.
     - In `Dem.sample(lat, lon, zoom)`: sample global DEM, then overlay `self.local_dem.blend(lat, lon, z_global)` directly at full native GeoTIFF resolution where covered (avoiding Web Mercator downsampling loss on 0.5–1 m LiDAR!).
     - In `Dem._load_tile` / `_make_tile`: skip `_mirror_get`/`_mirror_put` for tiles overlapping `self.local_dem`, and apply `_shift_to` datum bias alignment on distant z12–z14 tiles so `farview.py` joins cleanly with the local vertical datum.
     - In `Dem.coarse_at(lat, lon)`: return `False` inside valid `self.local_dem` coverage so grading treats local LiDAR as fine terrain.
2. **Satellite Tile Fetcher, Orthophoto Overlays & Caching (`engine/netfetch.py` + `src/scenery/satellite.py` NEW):**
   - Add polite `HostPolicy` for `server.arcgisonline.com` (rate limit, concurrency cap, retries, `Retry-After`, circuit breaker, `binary=True`) and safe default policy for custom XYZ/WMTS/Mapbox hosts in `engine/netfetch.py`.
   - `src/scenery/satellite.py`:
     - Built-in **ESRI World Imagery** source (`Z0–Z19`) + automatic fallback to EOX Sentinel-2 (`eox2023` -> `eox2016`), plus optional custom URL template (`{z}`, `{x}`, `{y}`, `{ty}`, `{apikey}`/`{access_token}`) read from local `settings.json` / private env hand-off (redacted from logs).
     - Persistent disk cache under `cache/satellite/<source_id>/<z>/<x>/<y>.jpg` (+ `.404` markers, atomic `staging.replace_cached`), included in `src/app/mapcache.py`.
     - `choose_zoom(tile_count, requested_zoom)` (`"auto"` -> Z18 for ≤ 60 tiles, Z17 for larger tracks; explicit `17`, `18`, or `19` honored).
     - `LocalOrtho(paths, feather_m=2.0)`: loads optional local GeoTIFF RGB/RGBA orthophotos via `rasterio`/`pyproj`, reprojects to each tile's ENU pixel grid with area-averaged/bilinear resampling, and feathers over the satellite basemap at top priority.
     - `render_tile(frame, tx, ty, tex_px, ...)`: warps fetched satellite tiles + local GeoTIFF orthophotos onto the exact 256 m tile ENU grid `(wx, wy)` with `imagery.tone_lut` (preventing double-darkened baked shadows in AC), returning `(TEX_PX, TEX_PX, 3)` RGB aligned to `ground.phased` / `ground.phased_uv`.
3. **Ground Texturing, PBR Road Preservation & Roadside Shoulder Blending (`src/scenery/roadtex.py`, `src/scenery/ground.py`, `src/scenery/farview.py`, `src/track/groundmaterial.py`, `src/track/groundquality.py`, `src/track/obj_to_kn5.py`):**
   - `src/scenery/roadtex.py`: add deterministic generators for 512 px tiled PBR road asphalt (diffuse + gloss alpha + tangent-space normal map), tiled roadside gravel/verge (diffuse + gloss + normal), and Hybrid neutral-mean micro-detail + terrain micro-normal maps.
   - `src/scenery/ground.py`:
     - In `ground.build`, check `BNE_GROUND_MODE` (`"procedural" | "satellite" | "hybrid"`).
     - When `"satellite"` or `"hybrid"`:
       - Replace the procedural comic landcover base with `satellite.render_tile(...)`.
       - Paint mapped roads, paths, and forecourts onto the road mask with a **feathered roadside shoulder/verge transition** (~1.0 m alpha ramp outside road edges) so satellite cars/shadows inside carriageways are cleanly replaced and the road-to-terrain seam blends naturally.
       - Inside road masks, keep `txDiffuse` near-white with subtle world-locked macro wear/mottle so `ksMultilayer_objsp_nm4` displays razor-sharp tiled PBR asphalt on `1ROAD_` meshes without losing macro road wear.
       - Record road/verge/terrain weight masks in `paint` (`editorinfo` tile archive) for `groundquality.write_realism`.
   - `src/track/groundquality.py` & `src/track/obj_to_kn5.py`:
     - Add `groundquality.write_realism(kn5_path, parts, mode, log)` called by `obj_to_kn5.convert` when `ground_mode in ("satellite", "hybrid")`:
       - Embeds shared 512 px PBR asphalt (diffuse + normal), roadside gravel/verge (diffuse + normal), and (in `hybrid` mode) terrain micro-detail (diffuse + normal) DDS textures once per KN5.
       - Writes per-tile BC7 RGBA weight masks (`R=road`, `G=verge/gravel`, `B=hybrid micro-detail`, `A=satellite base`) and updates every `ground_<tx>_<ty>` material via `groundmaterial.classic(...)` (`ksMultilayer_objsp_nm4`), keeping `txDiffuse` as the tile's phased satellite DDS!
       - Updates standalone `asphalt` material (used by `1ROAD_deck_` bridges/tunnels and approach strips) to use the matching PBR asphalt + normal map so bridge transitions are seamless.
   - `src/scenery/farview.py`:
     - When `ground_mode in ("satellite", "hybrid")`, render distant terrain tile textures from the satellite fetcher at Z12–Z15 instead of ESA WorldCover comic colors, falling back gracefully to WorldCover when offline.
4. **Build Options, Settings, File Picker, CLI & Server (`src/app/buildoptions.py`, `src/app/trackcode.py`, `src/app/settings.py`, `src/app/system.py`, `src/app/mapcache.py`, `src/generator.py`, `src/server.py`):**
   - `buildoptions.py`: validate `ground_mode` (`"procedural"|"satellite"|"hybrid"`, default `"procedural"`), `satellite_zoom` (`"auto"|17|18|19`, default `"auto"`), `local_dem_paths` (`list[str]`, default `[]`), `local_dem_feather_m` (`0..500`, default `80.0`), `local_ortho_paths` (`list[str]`, default `[]`), `road_smoothing` (`0.0..1.0`, default `0.0`), `road_crown_pct` (`0.0..3.0`, default `0.0`).
   - `trackcode.py`: add `M2L7-` prefix encoding portable realism options (`ground_mode`, `satellite_zoom`, `road_smoothing`, `road_crown_pct`), **explicitly excluding** machine-local file paths (`local_dem_paths`, `local_ortho_paths`) and private credentials (`satellite_url`, `satellite_api_key`).
   - `settings.py`: add `satellite_provider` (`"esri"|"custom"`), `satellite_url` (`None | str`), `satellite_api_key` (`None | str`) to `DEFAULTS`.
   - `system.py`: add `pick_files(title, patterns)` native file dialog (Windows PowerShell/OpenFileDialog + Linux zenity/kdialog/tkinter fallback, matching existing `pick_folder`).
   - `server.py`: wire new fields in `/api/settings`, `/api/build`, `/api/rebuild`, and add `POST /api/browse-geotiff` returning selected `.tif`/`.tiff` paths (with path validation). Mask `satellite_api_key` in `/api/settings` responses (`has_satellite_api_key: bool` or masked display) and never echo keys to logs.
   - `generator.py`: add CLI arguments (`--ground-mode`, `--satellite-zoom`, `--dem`, `--dem-feather`, `--ortho`, `--road-smoothing`, `--road-crown`) so full headless CLI `.kn5` builds support every new feature.
5. **TDD Unit Tests (`engine/tests/test_local_dem.py`, `test_satellite_ground.py`, `test_buildoptions_realism.py` NEW):**
   - Synthetic GeoTIFF fixtures written on the fly in UTM, GDA2020/MGA (`EPSG:7855`), State Plane feet (`EPSG:2229` or equivalent US survey feet), and WGS84 (`EPSG:4326`) with NoData holes: verify sub-centimeter reprojection accuracy, unit conversion, priority stacking, monotonic C² boundary feathering, `coarse_at() == False`, mirror-cache isolation, and `revisit.code_key()` invalidation.
   - Satellite tile fetcher tests (mocked HTTP server / `netfetch` stub): disk caching, 429 retry-after & fallback to EOX, custom URL + API key substitution without log leakage, local GeoTIFF orthophoto overlay priority, world-space planar UV alignment across adjacent tile seams, and PBR multilayer material slot validation (`NM4_SLOTS`).
   - Build options & trackcode tests: defaults, validation errors, `M2L7-` round-trip, and proof that local paths & API keys are never written to track codes.

---

### Lane C — Generator Page UI Controls (`ui/` + rebuilt `src/web/`)
**Strict ownership:** `ui/`, `src/web/` (generated via `bun run build`). Follows `ui/AGENTS.md` strictly (function components, hooks, CSS Modules beside each component, no element-tag global selectors, fixed-layout containers so the page never jumps).

1. **`ui/src/types.ts` & `ui/src/hooks/useNewTrack.ts` & `ui/src/hooks/useBuild.ts`:**
   - Extend `BuildOptions` with `ground_mode`, `satellite_zoom`, `local_dem_paths`, `local_dem_feather_m`, `local_ortho_paths`, `road_smoothing`, `road_crown_pct`.
   - Extend `Settings` with `satellite_provider`, `satellite_url`, `satellite_api_key_set`.
   - Set ergonomic defaults for new tracks in `useNewTrack.ts` (`ground_mode: "hybrid"` or `"procedural"` selectable cleanly; `satellite_zoom: "auto"`, `road_smoothing: 0.5`, `road_crown_pct: 1.5`, `local_dem_feather_m: 80`).
2. **`ui/src/components/BuildPanel.tsx` & `ui/src/components/BuildPanel.module.css`:**
   - **Ground Texture Mode:** 3-way `Seg` selector (`Stylized` | `Satellite` | `Hybrid`) with concise hint text.
   - **Satellite Settings (shown cleanly when Satellite or Hybrid is selected):** Zoom dropdown/segmented picker (`Auto`, `Z17`, `Z18`, `Z19`) + optional Local Orthophoto GeoTIFF picker (`Add GeoTIFF …`, removable path chips).
   - **Local LiDAR DEM (`.tif`/`.tiff`):** File picker button calling `POST /api/browse-geotiff` (plus text entry fallback when headless/no OS dialog), removable list of selected GeoTIFF filenames with full-path tooltip, and **Edge Feathering** range slider (`50 m`–`150 m`, step `10 m`, shown/enabled when at least one DEM file is attached).
   - **Road Smoothing & Cross-Section:** **Road smoothing** range slider (`0% Off` – `100% High`, step `5%`) + **Road crown** slider (`0.0%` – `2.0%`, step `0.5%`).
   - Keep status/hints in fixed-height containers so switching modes or dragging sliders never causes layout jumps.
3. **`ui/src/components/SettingsDialog.tsx` & `ui/src/components/SettingsDialog.module.css`:**
   - Add **Satellite Imagery** group inside Settings (overlay dialog — zero main-page layout shift):
     - Provider selector: `ESRI World Imagery (Default)` vs. `Custom XYZ / WMTS / Mapbox`.
     - Custom tile URL template input (with placeholder `https://.../{z}/{x}/{y}.png?access_token={apikey}`).
     - Password/masked API key input + Clear button, with clear note that keys remain local in `settings.json` and are never included in track codes.
4. **`ui/e2e/server.py` & `ui/src/components/BuildPanel.test.tsx` (NEW):**
   - Stub `/api/browse-geotiff` and new settings/build option fields in `ui/e2e/server.py`.
   - Add component unit tests (`BuildPanel.test.tsx`) and Chrome Playwright E2E check verifying all new controls render cleanly, persist selections, produce zero console errors, and cause zero layout jumps.
   - Run `cd ui && bun run check && bun run build` to compile updated `src/web/`.

---

## Independent Verification Gate (Read-Only Verifier Subagent)
After Lanes A, B, and C complete, spawn a **fresh, read-only Verifier subagent** to execute and report:
1. **New TDD Unit Tests:**
   - `.venv/bin/python tools/check.py test_road_smoothing test_local_dem test_satellite_ground test_buildoptions_realism test_part_order`
   - Confirm measurable longitudinal vertical-jerk reduction before vs. after, exact CRS reprojection + C² feathering, orthophoto UV alignment, and zero `test_part_order` violations.
2. **Rust Unit Tests & Binary Hygiene:**
   - `cargo test --locked --manifest-path native/earthfast/Cargo.toml`
   - Confirm `engine/earthfast.abi3.so` imports cleanly with `VERSION >= 138`, `AC_EXPORT_SPLINE_GRADE == 1`, `AC_EXPORT_CROWN == 1`, and zero builder username strings.
3. **Full Regression Suite & End-to-End Headless `.kn5` Build:**
   - `.venv/bin/python tools/check.py --fast` (confirm zero new failures across all test files).
   - Full headless `.kn5` build (via `.venv/bin/python tools/check.py` or a synthetic offline/cached mini-track `.kn5` verification if external OSRM/Mapterhorn hosts are restricted in the sandbox — reporting clearly what ran against live network vs. local fixtures!), checking:
     - Valid `.kn5` header, textures, `ksMultilayer_objsp_nm4` materials, and meshes via `track.kn5.scan`.
     - Every mesh has `< 65,535` vertices.
     - Valid AC physics prefixes (`1ROAD_`, `1GRAVEL_`, `1GRASS_`, `1KERB_`, `1WALL_`, `nocol_`) and `WALL` undefined in `surfaces.ini`.
4. **UI Verification:**
   - `cd ui && bun run check` (TypeScript, React hook rules, CSS Module check, unit tests).
   - Targeted Playwright Chrome test (`bun --bun x playwright test ... --project=chrome`) verifying new BuildPanel & SettingsDialog controls render cleanly with zero console errors or layout jumps.

---

## Risks & Mitigations
- **Network availability in cloud VM:** Outbound requests to OSRM/Mapterhorn/ESRI may be restricted in sandboxed runs; all new unit tests will use deterministic local mock servers / synthetic GeoTIFFs so TDD verification is 100% offline-reproducible, and the Verifier will explicitly report whether live-network `.kn5` checks ran or hit network restrictions.
- **Windows `.pyd` cross-compilation:** On this Linux devbox, `earthfast.abi3.so` builds natively; `engine/earthfast.pyd` (Windows) requires `x86_64-pc-windows-gnu` + MinGW `dlltool`. We will check availability during Phase 2 and, if unavailable in the VM, keep `Cargo.lock` strictly `windows-link`-free and provide the exact Windows rebuild verification step.
- **Backward compatibility with existing 316 tests & `measure.py`:** Defaulting `BNE_GROUND_MODE="procedural"` and `BNE_ROAD_SMOOTH="0.0"` in `buildoptions.DEFAULTS` (while surfacing Satellite/Hybrid and 50% Road Smoothing prominently in the UI `useNewTrack` defaults) keeps every existing unit test and test-track reference green without regressions.
