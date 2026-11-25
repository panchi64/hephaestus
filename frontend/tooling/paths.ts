import { join } from "node:path";

export const ROOT = join(import.meta.dir, "..");
export const DIST = join(ROOT, "dist");
export const PUBLIC = join(ROOT, "public");

/** The generated page shell both the dev server and the build bundle from. */
export const DOCUMENT = join(ROOT, ".build", "index.html");

/** Bun does not bundle `new Worker(new URL(...))`, so each worker is addressed by a
 *  fixed URL that the dev server routes and the build emits. */
export const DITHER_WORKER = join(ROOT, "src/ui/theme/dither.worker.ts");
export const PDF_WORKER = join(
  ROOT,
  "node_modules/pdfjs-dist/build/pdf.worker.min.mjs",
);

/** Where `/fonts/<name>` is looked up, in order. Only woff2 is served: every browser
 *  that runs this app takes it over the woff and ttf fallbacks KaTeX also lists. */
export const FONT_DIRS = [
  join(ROOT, "src/ui/theme/fonts"),
  join(ROOT, "node_modules/katex/dist/fonts"),
];
