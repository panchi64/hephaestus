import { mkdir } from "node:fs/promises";
import { dirname } from "node:path";
import { API_BASE_META } from "../src/lib/config";
import { NO_FLASH_SCRIPT } from "../src/ui/theme/no-flash";
import { API_BASE, DOCUMENT } from "./paths";

// A framed preview or plugin window can't navigate itself to another site with what it
// read in the URL: frame-src governs a frame's own navigations too. `blob:` is for HTML
// views, each sealed with its own policy when its blob is made (`lib/api/sealHtml.ts`).
const FRAME_POLICY = `frame-src 'self' blob: ${new URL(API_BASE).origin}`;

const HTML = `<!doctype html>
<html lang="en" data-theme="phosphor">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta http-equiv="content-security-policy" content="${FRAME_POLICY}" />
    <meta name="${API_BASE_META}" content="${API_BASE}" />
    <title>Hephaestus</title>
    <link rel="icon" href="../../public/favicon.ico" sizes="32x32" />
    <link rel="icon" href="../../public/favicon.svg" type="image/svg+xml" />
    <script>${NO_FLASH_SCRIPT}</script>
  </head>
  <body>
    <div id="app"></div>
    <script type="module" src="../../src/entry-client.tsx"></script>
  </body>
</html>
`;

/** Writes the page shell. It is generated rather than checked in because its parts are
 *  computed: the backend address and the frame policy built from it come from this
 *  process's environment, and the pre-paint script is the constant `no-flash.test.ts`
 *  verifies.
 *
 *  Left alone when it is already right: a write reloads every page that another dev server
 *  of this checkout has open. */
export async function writeDocument(): Promise<void> {
  const file = Bun.file(DOCUMENT);
  if ((await file.exists()) && (await file.text()) === HTML) return;
  await mkdir(dirname(DOCUMENT), { recursive: true });
  await Bun.write(DOCUMENT, HTML);
}
