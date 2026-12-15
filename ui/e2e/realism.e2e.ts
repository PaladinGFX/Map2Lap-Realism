// Realism build options, GeoTIFF pickers, road grading sliders, Satellite Imagery settings, and layout stability.
import {card, clickMap, expect, openSettings, test} from "./fixtures";

test("BuildPanel realism defaults, GeoTIFF pickers, road grading sliders, build & My tracks persistence", async ({page, backend}) => {
  await page.goto("/");
  const options = page.getByTestId("build-options");
  const modeGroup = options.getByTestId("ground-mode-group");
  await expect(modeGroup.getByRole("button", {name: "Hybrid", exact: true})).toHaveAttribute("aria-pressed", "true");

  const satSettings = options.getByTestId("satellite-settings");
  const zoomGroup = satSettings.getByRole("group", {name: "Satellite zoom"});
  await expect(zoomGroup.getByRole("button", {name: "Auto", exact: true})).toHaveAttribute("aria-pressed", "true");

  const featherSlider = options.getByTestId("dem-feather-slider");
  await expect(featherSlider).toHaveValue("80");
  await expect(featherSlider).toBeDisabled();
  await expect(options.getByTestId("dem-feather-value")).toHaveText("80 m");

  const smoothSlider = options.getByTestId("road-smoothing-slider");
  const crownSlider = options.getByTestId("road-crown-slider");
  await expect(smoothSlider).toHaveValue("50");
  await expect(options.getByTestId("road-smoothing-value")).toHaveText("50%");
  await expect(crownSlider).toHaveValue("1.5");
  await expect(options.getByTestId("road-crown-value")).toHaveText("1.5%");

  // Switching to Stylized disables satellite zoom and orthophoto controls; Satellite/Hybrid re-enables them.
  await modeGroup.getByRole("button", {name: "Stylized", exact: true}).click();
  await expect(zoomGroup.getByRole("button", {name: "Z18", exact: true})).toBeDisabled();
  await expect(satSettings.getByRole("textbox", {name: "Orthophoto GeoTIFF path"})).toBeDisabled();
  await modeGroup.getByRole("button", {name: "Satellite", exact: true}).click();
  await expect(zoomGroup.getByRole("button", {name: "Z18", exact: true})).toBeEnabled();
  await modeGroup.getByRole("button", {name: "Hybrid", exact: true}).click();
  await zoomGroup.getByRole("button", {name: "Z18", exact: true}).click();
  await expect(zoomGroup.getByRole("button", {name: "Z18", exact: true})).toHaveAttribute("aria-pressed", "true");

  // Local orthophoto picker via /api/browse-geotiff { kind: "ortho" } + manual entry + chip removal.
  await backend.post("/__test/browse-geotiff", {paths: ["/data/ortho_north.tif", "/data/ortho_extra.tiff"]});
  const orthoBrowse = page.waitForRequest(r => r.url().endsWith("/api/browse-geotiff"));
  await satSettings.getByRole("button", {name: /Add ortho GeoTIFF/}).click();
  expect((await orthoBrowse).postDataJSON()).toEqual({kind: "ortho"});
  await expect(satSettings.getByTestId("local-ortho-picker-chips")).toContainText("ortho_north.tif");
  await satSettings.getByRole("button", {name: "Remove ortho_extra.tiff"}).click();
  await expect(satSettings.getByTestId("local-ortho-picker-chips")).not.toContainText("ortho_extra.tiff");

  const orthoInput = satSettings.getByRole("textbox", {name: "Orthophoto GeoTIFF path"});
  await orthoInput.fill("/manual/ortho_south.tif");
  await satSettings.getByTestId("local-ortho-picker").getByRole("button", {name: "Add", exact: true}).click();
  await expect(satSettings.getByTestId("local-ortho-picker-chips")).toContainText("ortho_south.tif");

  // Local LiDAR DEM picker via /api/browse-geotiff { kind: "dem" }, 409 error fallback, and Edge feathering.
  await backend.post("/__test/browse-geotiff", {paths: [], error: "No OS file picker in headless mode"});
  const demPicker = options.getByTestId("local-dem-picker");
  const demBrowse = page.waitForRequest(r => r.url().endsWith("/api/browse-geotiff"));
  await demPicker.getByRole("button", {name: /Add DEM GeoTIFF/}).click();
  expect((await demBrowse).postDataJSON()).toEqual({kind: "dem"});
  await expect(demPicker).toContainText("No OS file picker in headless mode");

  await backend.post("/__test/browse-geotiff", {paths: ["/lidar/west_1m.tif"], error: null});
  await demPicker.getByRole("button", {name: /Add DEM GeoTIFF/}).click();
  await expect(demPicker.getByTestId("local-dem-picker-chips")).toContainText("west_1m.tif");
  await expect(featherSlider).toBeEnabled();

  const demInput = demPicker.getByRole("textbox", {name: "LiDAR DEM GeoTIFF path"});
  await demInput.fill("/lidar/east_1m.tiff");
  await demInput.press("Enter");
  await expect(demPicker.getByTestId("local-dem-picker-chips")).toContainText("east_1m.tiff");

  await featherSlider.fill("120");
  await expect(options.getByTestId("dem-feather-value")).toHaveText("120 m");
  await smoothSlider.fill("75");
  await expect(options.getByTestId("road-smoothing-value")).toHaveText("75%");
  await crownSlider.fill("2");
  await expect(options.getByTestId("road-crown-value")).toHaveText("2.0%");

  await page.getByLabel("Track name").fill("Realism Valley");
  await clickMap(page, 0.3, 0.3);
  await clickMap(page, 0.6, 0.6);

  const buildReq = page.waitForRequest(r => r.url().endsWith("/api/build"));
  await page.locator("#go").click();
  expect((await buildReq).postDataJSON()).toMatchObject({
    ground_mode: "hybrid",
    satellite_zoom: 18,
    local_dem_paths: ["/lidar/west_1m.tif", "/lidar/east_1m.tiff"],
    local_dem_feather_m: 120,
    local_ortho_paths: ["/data/ortho_north.tif", "/manual/ortho_south.tif"],
    road_smoothing: 0.75,
    road_crown_pct: 2,
  });
  await expect(card(page)).toContainText("Installed in Assetto Corsa.");

  // Persistence in My tracks across reload and rebuild.
  await page.reload();
  await page.getByTestId("nav-my-tracks").click();
  await page.locator("#pane-mine").getByRole("button").filter({hasText: "Realism Valley"}).click();
  await expect(modeGroup.getByRole("button", {name: "Hybrid", exact: true})).toHaveAttribute("aria-pressed", "true");
  await expect(zoomGroup.getByRole("button", {name: "Z18", exact: true})).toHaveAttribute("aria-pressed", "true");
  await expect(demPicker.getByTestId("local-dem-picker-chips")).toContainText("west_1m.tif");
  await expect(satSettings.getByTestId("local-ortho-picker-chips")).toContainText("ortho_south.tif");
  await expect(featherSlider).toHaveValue("120");
  await expect(smoothSlider).toHaveValue("75");
  await expect(crownSlider).toHaveValue("2");

  const rebuildReq = page.waitForRequest(r => r.url().endsWith("/api/rebuild"));
  await page.locator("#go").click();
  expect((await rebuildReq).postDataJSON()).toMatchObject({
    ground_mode: "hybrid",
    satellite_zoom: 18,
    local_dem_paths: ["/lidar/west_1m.tif", "/lidar/east_1m.tiff"],
    local_dem_feather_m: 120,
    local_ortho_paths: ["/data/ortho_north.tif", "/manual/ortho_south.tif"],
    road_smoothing: 0.75,
    road_crown_pct: 2,
  });
});

test("BuildPanel causes zero layout jump when switching ground_mode or adding/removing GeoTIFFs", async ({page, backend}) => {
  await page.goto("/");
  const options = page.getByTestId("build-options");
  const demSection = options.getByTestId("local-dem-settings");
  const gradingSection = options.getByTestId("road-grading-settings");
  const buildBtn = page.getByTestId("build-action");

  const layoutTop = (locator: typeof demSection) => locator.evaluate(el => {
    const scroller = el.closest('[data-testid="build-options"]')!;
    return el.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  });

  const snap = async () => ({
    dem: await layoutTop(demSection),
    grading: await layoutTop(gradingSection),
    panel: (await options.boundingBox())!,
    build: (await buildBtn.boundingBox())!,
  });

  const initial = await snap();

  for (const label of ["Stylized", "Satellite", "Hybrid"] as const) {
    await options.getByTestId("ground-mode-group").getByRole("button", {name: label, exact: true}).click();
    const afterMode = await snap();
    expect(Math.abs(afterMode.dem - initial.dem)).toBeLessThan(0.5);
    expect(Math.abs(afterMode.grading - initial.grading)).toBeLessThan(0.5);
    expect(Math.abs(afterMode.panel.height - initial.panel.height)).toBeLessThan(0.5);
    expect(Math.abs(afterMode.build.y - initial.build.y)).toBeLessThan(0.5);
  }

  // Trigger a 409 error and attach multiple DEM & Ortho GeoTIFFs, then remove them.
  await backend.post("/__test/browse-geotiff", {paths: [], error: "No dialog"});
  await options.getByTestId("local-dem-picker").getByRole("button", {name: /Add DEM GeoTIFF/}).click();
  await backend.post("/__test/browse-geotiff", {
    paths: ["/lidar/tile_1.tif", "/lidar/tile_2.tif", "/lidar/tile_3.tif", "/lidar/tile_4.tif"],
    error: null,
  });
  await options.getByTestId("local-dem-picker").getByRole("button", {name: /Add DEM GeoTIFF/}).click();
  await options.getByTestId("local-ortho-picker").getByRole("button", {name: /Add ortho GeoTIFF/}).click();

  const withFiles = await snap();
  expect(Math.abs(withFiles.dem - initial.dem)).toBeLessThan(0.5);
  expect(Math.abs(withFiles.grading - initial.grading)).toBeLessThan(0.5);
  expect(Math.abs(withFiles.panel.height - initial.panel.height)).toBeLessThan(0.5);
  expect(Math.abs(withFiles.build.y - initial.build.y)).toBeLessThan(0.5);

  await options.getByTestId("local-dem-picker").getByRole("button", {name: "Remove tile_1.tif"}).click();
  const afterRemove = await snap();
  expect(Math.abs(afterRemove.grading - initial.grading)).toBeLessThan(0.5);
  expect(Math.abs(afterRemove.panel.height - initial.panel.height)).toBeLessThan(0.5);
  expect(Math.abs(afterRemove.build.y - initial.build.y)).toBeLessThan(0.5);
});

test("SettingsDialog Satellite Imagery persists provider/URL across reopen and reload while keeping API key masked", async ({page}) => {
  await page.goto("/");
  await openSettings(page, "General");
  const dialog = page.getByRole("dialog", {name: "Settings"});
  const provider = dialog.getByLabel("Satellite provider");
  const urlInput = dialog.getByLabel("Custom tile URL template");
  const keyInput = dialog.getByLabel("Satellite API key");
  const clearBtn = dialog.getByRole("button", {name: "Clear", exact: true});
  const testingHeading = dialog.getByRole("heading", {name: "Testing"});

  await expect(provider).toHaveValue("esri");
  await expect(urlInput).toBeDisabled();
  await expect(keyInput).toBeDisabled();
  await expect(keyInput).toHaveValue("");
  await expect(clearBtn).toBeDisabled();

  const testingBefore = (await testingHeading.boundingBox())!;
  await provider.selectOption("custom");
  await expect(urlInput).toBeEnabled();
  await expect(keyInput).toBeEnabled();
  const testingAfter = (await testingHeading.boundingBox())!;
  expect(Math.abs(testingAfter.y - testingBefore.y)).toBeLessThan(0.5);

  await urlInput.fill("https://tiles.example.org/{z}/{x}/{y}.png?access_token={apikey}");
  await urlInput.press("Enter");
  await expect.poll(async () => (await (await page.request.get("/api/settings")).json()).satellite_url)
    .toBe("https://tiles.example.org/{z}/{x}/{y}.png?access_token={apikey}");

  await keyInput.fill("secret-token-value");
  await keyInput.press("Enter");
  await expect.poll(async () => (await (await page.request.get("/api/settings")).json()).satellite_api_key_set).toBe(true);
  await expect(keyInput).toHaveValue("");
  await expect(clearBtn).toBeEnabled();
  await expect(dialog.getByTestId("satellite-settings-note")).toContainText("saved locally");

  const apiSettings = await (await page.request.get("/api/settings")).json();
  expect(apiSettings).not.toHaveProperty("satellite_api_key");
  expect(JSON.stringify(apiSettings)).not.toContain("secret-token-value");

  // Reopen dialog and reload page: provider & URL persist, raw key stays masked/empty.
  await dialog.getByTestId("settings-close").click();
  await openSettings(page, "General");
  await expect(dialog.getByLabel("Satellite provider")).toHaveValue("custom");
  await expect(dialog.getByLabel("Custom tile URL template")).toHaveValue("https://tiles.example.org/{z}/{x}/{y}.png?access_token={apikey}");
  await expect(dialog.getByLabel("Satellite API key")).toHaveValue("");
  await expect(dialog.getByRole("button", {name: "Clear", exact: true})).toBeEnabled();

  await page.reload();
  await openSettings(page, "General");
  await expect(dialog.getByLabel("Satellite provider")).toHaveValue("custom");
  await expect(dialog.getByLabel("Custom tile URL template")).toHaveValue("https://tiles.example.org/{z}/{x}/{y}.png?access_token={apikey}");
  await expect(dialog.getByLabel("Satellite API key")).toHaveValue("");

  // Editing URL without typing a new key preserves the stored key.
  await dialog.getByLabel("Custom tile URL template").fill("https://tiles.example.org/v2/{z}/{x}/{y}.jpg?key={apikey}");
  await dialog.getByLabel("Custom tile URL template").press("Enter");
  await expect.poll(async () => (await (await page.request.get("/api/settings")).json()).satellite_url)
    .toBe("https://tiles.example.org/v2/{z}/{x}/{y}.jpg?key={apikey}");
  expect((await (await page.request.get("/api/settings")).json()).satellite_api_key_set).toBe(true);

  // Clear button clears the stored API key.
  await dialog.getByRole("button", {name: "Clear", exact: true}).click();
  await expect.poll(async () => (await (await page.request.get("/api/settings")).json()).satellite_api_key_set).toBe(false);
  await expect(dialog.getByRole("button", {name: "Clear", exact: true})).toBeDisabled();
});
