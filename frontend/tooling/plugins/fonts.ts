import type { BunPlugin } from "bun";
import { basename } from "node:path";

/** Keeps font files out of the CSS. Bun inlines every `url()` font as a data URL, which
 *  for KaTeX's sixty files is over a megabyte of stylesheet; this leaves each as a
 *  request to `/fonts/<name>`, which `paths.ts:FONT_DIRS` is served and copied from. */
const fonts: BunPlugin = {
  name: "font-files",
  setup(build) {
    build.onResolve({ filter: /\.(woff2?|ttf)$/ }, ({ path }) => ({
      path: `/fonts/${basename(path)}`,
      external: true,
    }));
  },
};

export default fonts;
