import { join, normalize } from "node:path";
import { parseArgs } from "node:util";
import { DIST } from "./paths";

const { values } = parseArgs({
  options: {
    host: { type: "string", default: "127.0.0.1" },
    port: { type: "string", default: "5173" },
  },
});

const server = Bun.serve({
  hostname: values.host,
  port: Number(values.port),
  async fetch(request) {
    // `normalize` folds any `..` before the join, so a path cannot leave `dist/`.
    const path = normalize(decodeURIComponent(new URL(request.url).pathname));
    const file = Bun.file(join(DIST, path));
    if (path !== "/" && (await file.exists())) return new Response(file);
    // Every other path is a client-side route.
    return new Response(Bun.file(join(DIST, "index.html")));
  },
});

console.log(`serving ${DIST} on ${server.url}`);
