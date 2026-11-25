import { transformAsync } from "@babel/core";
import type { BunPlugin } from "bun";

/** Compiles `.tsx` with Solid's JSX compiler; Bun's own transform only emits
 *  React-style calls. Babel rewrites the JSX and Bun strips the types afterwards.
 *
 *  `"ssr"` is for `bun test`: Bun resolves `solid-js/web` through its "node" condition
 *  to the server build there, and DOM output throws against it at import. */
export function solidJsx(generate: "dom" | "ssr"): BunPlugin {
  return {
    name: "solid-jsx",
    setup(build) {
      build.onLoad({ filter: /\.tsx$/ }, async ({ path }) => {
        const result = await transformAsync(await Bun.file(path).text(), {
          filename: path,
          babelrc: false,
          configFile: false,
          parserOpts: { plugins: ["jsx", "typescript"] },
          presets: [["babel-preset-solid", { generate, hydratable: false }]],
        });
        if (result?.code == null)
          throw new Error(`Babel produced no code for ${path}`);
        return { contents: result.code, loader: "ts" };
      });
    },
  };
}
