import { transformAsync } from "@solidjs/compiler";
import type { BunPlugin } from "bun";

/** Compiles `.tsx` with Solid's JSX compiler; Bun's own transform only emits
 *  React-style calls. The compiler rewrites the JSX and Bun strips the types afterwards.
 *
 *  `"ssr"` is for `bun test`: Bun resolves `@solidjs/web` through its "node" condition
 *  to the server build there, and DOM output throws against it at import. */
export function solidJsx(
  generate: "dom" | "ssr",
  { dev = false }: { dev?: boolean } = {},
): BunPlugin {
  return {
    name: "solid-jsx",
    setup(build) {
      build.onLoad({ filter: /\.tsx$/ }, async ({ path }) => {
        const { code } = await transformAsync(await Bun.file(path).text(), {
          filename: path,
          generate,
          hydratable: false,
          dev,
        });
        return { contents: code, loader: "ts" };
      });
    },
  };
}
