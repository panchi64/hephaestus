import { basename, join } from "node:path";
import { parseArgs } from "node:util";
import { writeDocument } from "./document";
import {
  DITHER_WORKER,
  DOCUMENT,
  FONT_DIRS,
  PDF_WORKER,
  PUBLIC,
} from "./paths";

const { values } = parseArgs({
  options: {
    host: { type: "string", default: "127.0.0.1" },
    port: { type: "string", default: "5173" },
  },
});

async function firstExisting(paths: string[]): Promise<Response> {
  for (const path of paths) {
    const file = Bun.file(path);
    if (await file.exists()) return new Response(file);
  }
  return new Response("Not found", { status: 404 });
}

async function ditherWorker(): Promise<Response> {
  const built = await Bun.build({
    entrypoints: [DITHER_WORKER],
    target: "browser",
  });
  const [script] = built.outputs;
  if (!built.success || !script)
    return new Response(built.logs.join("\n"), { status: 500 });
  return new Response(script, {
    headers: { "content-type": "text/javascript" },
  });
}

await writeDocument();
const page: Bun.HTMLBundle = (await import(DOCUMENT)).default;

// A taken port is an error, not a reason to move: the backend's CORS list and every
// URL the dev instance hands out name this exact origin.
const server = Bun.serve({
  hostname: values.host,
  port: Number(values.port),
  development: true,
  routes: {
    "/dither.worker.js": ditherWorker,
    "/pdf.worker.min.mjs": () => new Response(Bun.file(PDF_WORKER)),
    "/fonts/:name": (request) =>
      firstExisting(
        FONT_DIRS.map((dir) => join(dir, basename(request.params.name))),
      ),
    "/favicon.ico": () => new Response(Bun.file(join(PUBLIC, "favicon.ico"))),
    "/favicon.svg": () => new Response(Bun.file(join(PUBLIC, "favicon.svg"))),
    "/*": page,
  },
});

console.log(`frontend dev server on ${server.url}`);
