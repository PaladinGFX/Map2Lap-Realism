// `bun run build`: the page into src/web, where the server (src/server.py) and the release take it from. Users need no Bun.
import {copyFileSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {basename, join} from "node:path";

const OUT = join(import.meta.dir, "..", "src", "web");

rmSync(OUT, {recursive: true, force: true});
const built = await Bun.build({
  entrypoints: [join(import.meta.dir, "index.html"), join(import.meta.dir, "src/editor/tools/scatter.worker.ts"),
               join(import.meta.dir, "src/editor/scene/geometry.worker.ts")],
  outdir: OUT,
  minify: true,
  splitting: true,              // (the 3D view with three.js in a part of its own: loaded on the Editor tab's first visit)
  define: {"process.env.NODE_ENV": JSON.stringify("production")},
});
if (!built.success) {
  for (const log of built.logs) console.error(log);
  process.exit(1);
}

// Bun 1.2.14 HTML bundling with splitting can rewrite dynamic import() of lazy TSX modules to their split CSS filename.
const cssAssets = built.outputs.filter(o => o.kind === "asset" && o.path.endsWith(".css") && o.loader === "tsx");
const tsxChunks = built.outputs.filter(o => o.kind === "chunk" && o.path.endsWith(".js") && o.loader === "tsx");
if (cssAssets.length && cssAssets.length === tsxChunks.length) {
  const cssToJs = new Map(cssAssets.map((css, i) => [basename(css.path), basename(tsxChunks[i].path)]));
  for (const out of built.outputs) {
    if (!out.path.endsWith(".js")) continue;
    let text = readFileSync(out.path, "utf8");
    let changed = false;
    for (const [cssFile, jsFile] of cssToJs) {
      const target = `./${cssFile}`;
      if (text.includes(target)) {
        text = text.replaceAll(target, `./${jsFile}`);
        changed = true;
      }
    }
    if (changed) writeFileSync(out.path, text, "utf8");
  }
}

for (const file of built.outputs) console.log(file.path, `${(file.size / 1024).toFixed(0)} KB`);
copyFileSync(join(import.meta.dir, "assets/editorgeometry.wasm"), join(OUT, "editorgeometry.wasm"));
