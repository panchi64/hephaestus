import { join } from "node:path";
import { DEFAULT_API_BASE } from "../src/lib/config";

export const ROOT = join(import.meta.dir, "..");
export const DIST = join(ROOT, "dist");
export const PUBLIC = join(ROOT, "public");

export const API_BASE = process.env.PUBLIC_API_BASE ?? DEFAULT_API_BASE;
if (!URL.canParse(API_BASE))
  throw new Error(
    `PUBLIC_API_BASE must be an absolute URL such as http://127.0.0.1:8000, not "${API_BASE}"`,
  );

/** The generated page shell both the dev server and the build bundle from. It bakes in
 *  the backend address, so each address gets its own file: a smoke run's dev server
 *  must not repoint a running dev instance's page. */
export const DOCUMENT = join(
  ROOT,
  ".build",
  new URL(API_BASE).host.replaceAll(/[^\w.-]/g, "-"),
  "index.html",
);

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
