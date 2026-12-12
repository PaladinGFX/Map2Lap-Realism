import {Fragment, useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import {ModelPreview} from "../library/ModelPreview";
import frame from "../library/ImportDialog.module.css";
import {houseBasement, houseFloors, type HouseEdit, type TrackEdits} from "../state/edits";
import styles from "./HouseDialog.module.css";
import {ToolProgress} from "./ToolToasts";

const fields = [["roof", "Roof shape"], ["roofColour", "Roof colour"], ["roofMaterial", "Roof material"], ["chimney", "Chimney"], ["facade", "Facade material"],
  ["facadeColour", "Facade colour"], ["facadeUpper", "Upper floor material"], ["facadeUpperColour", "Upper floor colour"],
  ["facadePlinth", "Plinth material"], ["facadePlinthColour", "Plinth colour"],
  ["facadeBasement", "Basement material"], ["facadeBasementColour", "Basement colour"],
  ["windows", "Windows"], ["windowColour", "Frame colour"], ["shopfront", "Shop windows"], ["shopfrontColour", "Shop frame colour"],
  ["door", "Door"], ["doorColour", "Door colour"], ["wallSign", "Wall sign"], ["wallSignColour", "Wall sign colour"],
  ["bladeSign", "Projecting sign"], ["bladeSignColour", "Projecting sign colour"]] as const;
const painted = {windows: new Set(["cross", "glazed", "barred"]), door: new Set(["wood", "single", "double"])};
function usesModel(key: keyof typeof painted, choice?: string) { return !!choice && !painted[key].has(choice); }

type Field = typeof fields[number][0];
const fittingSource = {shopfront: "sourceShopfront", wallSign: "sourceWallSign", bladeSign: "sourceBladeSign"} as const;
const fittingColours = {shopfrontColour: "shopfront", wallSignColour: "wallSign", bladeSignColour: "bladeSign"} as const;
type Options = Record<Field, Record<string, string>> & {sourceWindowDensity?: number; hiddenCount?: number; sourceHiddenCount?: number; sourceFloors?: number;
  sourceBasement?: boolean; sourcePlinthHeight?: number; floorHeight?: number; blenderFacades?: string[];
  sourceShopfront?: string; sourceWallSign?: string; sourceBladeSign?: string; sourceWallSignText?: string; sourceBladeSignText?: string};

function Choices({field, options, blender}: {field: Field; options: [string, string][]; blender?: string[]}) {
  const option = ([value, title]: [string, string]) => <option key={value} value={value}>{title}</option>;
  if (field === "windows" || field === "door") return <>
    <optgroup label="3D models">{options.filter(([id]) => usesModel(field, id)).map(option)}</optgroup>
    <optgroup label={field === "door" ? "Painted doors" : "Painted windows"}>{options.filter(([id]) => painted[field].has(id)).map(option)}</optgroup>
  </>;
  if (field.startsWith("facade") && !field.endsWith("Colour") && blender?.length) return <>
    <optgroup label="Blender materials">{options.filter(([id]) => blender.includes(id)).map(option)}</optgroup>
    <optgroup label="Generator materials">{options.filter(([id]) => !blender.includes(id)).map(option)}</optgroup>
  </>;
  return <>{options.map(option)}</>;
}

export function HouseDialog({name, initial, edits, close}: {name: string; initial: HouseEdit; edits: TrackEdits; close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [house, setHouse] = useState(initial);
  const [preview, setPreview] = useState<{house: HouseEdit; file: File; options: Options} | null>(null);
  const [removing, setRemoving] = useState(false);
  const [draftDensity, setDensity] = useState<number | null>(null);
  const [error, setError] = useState(""), [applying, setApplying] = useState(false);
  const options = preview?.options;
  const sourceDensity = options?.sourceWindowDensity ?? 100;
  const density = draftDensity ?? house.windowDensity ?? sourceDensity;
  const sourceFloors = options?.sourceFloors, added = house.addedFloors ?? 0;
  const basement = !!(options?.sourceBasement || house.basement);
  const sourcePlinth = options?.sourcePlinthHeight ?? Math.min(.45, options?.floorHeight ?? .45);
  const changed = (Object.keys({...initial, ...house}) as (keyof HouseEdit)[]).some(key => initial[key] !== house[key]);

  function update(next: HouseEdit) {
    setError(""); setHouse(next);
  }
  function fittingStyle(key: keyof typeof fittingSource) {
    return house[key] || options?.[fittingSource[key]];
  }
  function select(key: Field, value: string) {
    const next = {...house};
    if (value) next[key] = value; else delete next[key];
    if (key === "chimney" && (!value || value === "none")) delete next.chimneyAt;
    if (key === "windows" && !usesModel("windows", next.windows)) delete next.windowColour;
    if (key === "door" && !usesModel("door", next.door)) delete next.doorColour;
    if (key === "shopfront" && (!value || value === "painted")) delete next.shopfrontColour;
    if (key === "wallSign" && !value) { delete next.wallSignColour; delete next.wallSignText; }
    if (key === "bladeSign" && !value) { delete next.bladeSignColour; delete next.bladeSignText; }
    if (key in fittingColours && value) {
      const fitting = fittingColours[key as keyof typeof fittingColours];
      next[fitting] = fittingStyle(fitting);
    }
    if (!next.facadePlinth && !next.facadePlinthColour) delete next.plinthHeight;
    update(next);
  }
  function dimension(key: "plinthHeight" | "windowDensity", value: number, original: number) {
    if (value === (house[key] ?? original)) return;
    const next = {...house};
    if (value === original) delete next[key]; else next[key] = value;
    update(next);
  }
  useEffect(() => { const el = dialog.current!; el.showModal(); return () => el.close(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      const response = await fetch(`/api/editor/${encodeURIComponent(name)}/house-preview`, {
        method: "POST", headers: {"Content-Type": "application/json"}, signal: controller.signal,
        body: JSON.stringify({base: edits.boundRevision(), house})});
      if (!response.ok) throw new Error((await response.json()).error ?? "Could not load this house");
      const options: Options = JSON.parse(response.headers.get("X-House-Options")!);
      const file = new File([await response.blob()], "house.glb");
      if (!controller.signal.aborted) { setPreview({house, file, options}); setError(""); }
    }
    const request = () => { void load().catch(e => { if (!controller.signal.aborted) setError(e.message); }); };
    // Let consecutive keystrokes share one textured preview.
    const timer = house.wallSignText !== undefined || house.bladeSignText !== undefined
      ? window.setTimeout(request, 200) : undefined;
    if (timer === undefined) request();
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [name, edits, house]);
  const progress = applying ? "Applying house changes…" : house !== preview?.house ? "Loading preview…" : null;
  async function apply() {
    setApplying(true);
    await edits.inTurn(async () => {
      if (!edits.canEdit()) { setError("The track changed. Reopen the house."); return; }
      edits.setHouse(house);
      edits.saveNow();
      if (await edits.saved() !== null) close();
      else setError(edits.state().error ?? "Could not apply the house edit");
    });
    setApplying(false);
  }
  return createPortal(<dialog ref={dialog} className={`${frame.dialog} ${styles.dialog}`} aria-labelledby="edit-house-title"
    onCancel={event => { event.preventDefault(); if (!applying) close(); }}>
    <form className={`${frame.form} ${styles.form}`} onSubmit={event => { event.preventDefault(); void apply(); }}>
      <h2 id="edit-house-title">Edit house</h2>
      <div className={styles.content}>
        <div className={styles.look}>{preview ? <ModelPreview file={preview.file} elevated
          onPickWindow={removing && house === preview.house && !applying
            ? (address, removed) => update({...house, hiddenWindows: [...removed, address]}) : undefined}
          onPickRoof={!removing && house.chimney && house.chimney !== "none" && house === preview.house && !applying
            ? (x, z) => update({...house, chimneyAt: [x, z]}) : undefined} /> : <div className={styles.placeholder} />}
          {Object.keys(options?.windows ?? {}).some(style => usesModel("windows", style)) &&
            <div className={styles.windowTools}>
              <button type="button" aria-pressed={removing} disabled={applying} onClick={() => setRemoving(!removing)}>Remove windows</button>
              {!!options?.hiddenCount && <button type="button" disabled={applying || house !== preview?.house}
                onClick={() => {
                  const next = {...house};
                  if (options.sourceHiddenCount) next.hiddenWindows = []; else delete next.hiddenWindows;
                  update(next);
                }}>Restore windows ({options.hiddenCount})</button>}
            </div>}
        </div>
        <div className={styles.settings}>
          {sourceFloors !== undefined && <>
            <div className={styles.floors} role="group" aria-label="Floors">Floors
              <div className={styles.stepper}>
                <button type="button" aria-label="Remove floor" disabled={applying || !added}
                  onClick={() => update(houseFloors(house, sourceFloors, added - 1))}>−</button>
                <output aria-label="Floor count">{sourceFloors + added}</output>
                <button type="button" aria-label="Add floor" disabled={applying || added >= 32}
                  onClick={() => update(houseFloors(house, sourceFloors, added + 1))}>+</button>
              </div>
            </div>
            <label className={styles.basement}><input type="checkbox" checked={basement} disabled={applying || options?.sourceBasement}
              onChange={event => update(houseBasement(house, event.target.checked))} /> Basement</label>
          </>}
          {fields.map(([key, label]) => {
            if (key === "windowColour" && !usesModel("windows", house.windows) || key === "doorColour" && !usesModel("door", house.door)) return null;
            const choices = Object.entries(options?.[key] ?? {});
            if (key in fittingSource && !choices.length) return null;
            if (key in fittingColours) {
              const style = fittingStyle(fittingColours[key as keyof typeof fittingColours]);
              if (!style || style === "painted") return null;
            }
            const zone = key.startsWith("facadeUpper") || key.startsWith("facadePlinth") || key.startsWith("facadeBasement");
            const sign = key === "wallSignColour" || key === "bladeSignColour" ? fittingColours[key] : undefined;
            const textKey = sign === "wallSign" ? "wallSignText" : "bladeSignText";
            const sourceText = sign === "wallSign" ? options?.sourceWallSignText : options?.sourceBladeSignText;
            if (zone && !choices.length || key.startsWith("facadeBasement") && !basement ||
                key.startsWith("facadeUpper") && sourceFloors !== undefined && sourceFloors + added < 2) return null;
            return <Fragment key={key}>
              <label className={`${frame.field} ${styles.field}`} data-right={key.endsWith("Colour") || key === "chimney"}>{label}
                <select value={house[key] ?? ""} disabled={!choices.length || applying} onChange={event => select(key, event.target.value)}>
                  <option value="">{preview && !choices.length ? "Unavailable on this house" : zone ? "Same as facade" : "Original"}</option>
                  <Choices field={key} options={choices} blender={options?.blenderFacades} />
                </select>
              </label>
              {sign && <label className={`${frame.field} ${styles.field} ${styles.lettering}`}>
                {sign === "wallSign" ? "Wall sign text" : "Projecting sign text"}
                <input type="text" maxLength={64} disabled={applying} value={house[textKey] ?? sourceText ?? ""}
                  onChange={event => update({...house, [sign]: fittingStyle(sign), [textKey]: event.target.value})} />
              </label>}
              {key === "facadePlinthColour" && (house.facadePlinth || house.facadePlinthColour) && options?.floorHeight !== undefined &&
                <label className={`${frame.field} ${styles.field}`}>Plinth height (m)
                  <input type="number" step="any" min={0} max={options.floorHeight} defaultValue={house.plinthHeight ?? sourcePlinth} disabled={applying}
                    onChange={event => { const input = event.currentTarget;
                      if (input.validity.valid && input.value !== "") dimension("plinthHeight", input.valueAsNumber, sourcePlinth);
                    }} onBlur={event => { if (event.currentTarget.value === "") {
                      event.currentTarget.value = String(sourcePlinth); dimension("plinthHeight", sourcePlinth, sourcePlinth);
                    }}} />
                </label>}
            </Fragment>;
          })}
          {Object.keys(options?.windows ?? {}).some(style => usesModel("windows", style)) &&
            <label className={styles.density}>Windows per row <span>{density}%</span>
              <input aria-label="Windows per row" aria-valuetext={`${density}%`} type="range" min={0} max={100} step={1}
                value={density} disabled={applying} onChange={event => setDensity(event.currentTarget.valueAsNumber)}
                onPointerUp={event => dimension("windowDensity", event.currentTarget.valueAsNumber, sourceDensity)}
                onKeyUp={event => dimension("windowDensity", event.currentTarget.valueAsNumber, sourceDensity)}
                onBlur={event => dimension("windowDensity", event.currentTarget.valueAsNumber, sourceDensity)} />
            </label>}
        </div>
        <div className={styles.status}>{error ? <p role="alert" className={frame.error}>{error}</p> : progress && <p role="status" className={frame.note}><ToolProgress label={progress} /></p>}
        </div>
      </div>
      <div className={frame.buttons}><button type="button" disabled={applying} onClick={close}>Cancel</button>
        <button className={frame.primary} type="submit" disabled={!changed || house !== preview?.house || applying || !!error}>Apply</button></div>
    </form>
  </dialog>, document.body);
}
