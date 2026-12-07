import tailwind from "bun-plugin-tailwind";
import { cp, rm } from "node:fs/promises";
import { basename, join } from "node:path";
import { writeDocument } from "./document";
import {
  DIST,
  DITHER_WORKER,
  DOCUMENT,
  FONT_DIRS,
  PDF_WORKER,
  PUBLIC,
} from "./paths";
import fonts from "./plugins/fonts";
import { solidJsx } from "./solidJsx";

await writeDocument();
await rm(DIST, { recursive: true, force: true });

const result = await Bun.build({
  entrypoints: [DOCUMENT, DITHER_WORKER],
  outdir: DIST,
  target: "browser",
  splitting: true,
  minify: true,
  publicPath: "/",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  // The page and the worker keep their names: the page is the server's fallback and
  // the worker is fetched from a fixed URL.
  naming: { entry: "[name].[ext]" },
  plugins: [solidJsx("dom"), fonts, tailwind],
});
for (const log of result.logs) console.log(String(log));
if (!result.success) process.exit(1);

await cp(PUBLIC, DIST, { recursive: true });
await cp(PDF_WORKER, join(DIST, basename(PDF_WORKER)));
for (const dir of FONT_DIRS)
  for await (const name of new Bun.Glob("*.woff2").scan(dir))
    await cp(join(dir, name), join(DIST, "fonts", name));

console.log(`built ${result.outputs.length} files into ${DIST}`);
