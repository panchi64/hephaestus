// @refresh reload
import { createHandler, StartServer } from "@solidjs/start/server";
import { API_BASE } from "~/lib/config";
import { NO_FLASH_SCRIPT } from "~/ui/theme/no-flash";

// A framed preview or plugin window can't navigate itself to another site with what it
// read in the URL: frame-src governs a frame's own navigations too. `blob:` is for HTML
// views, each sealed with its own policy when its blob is made (`lib/api/sealHtml.ts`).
const FRAME_POLICY = `frame-src 'self' blob: ${new URL(API_BASE).origin}`;

export default createHandler(() => (
  <StartServer
    document={({ assets, children, scripts }) => (
      <html lang="en" data-theme="phosphor">
        <head>
          <meta charset="utf-8" />
          <meta name="viewport" content="width=device-width, initial-scale=1" />
          <meta http-equiv="content-security-policy" content={FRAME_POLICY} />
          <title>Hephaestus</title>
          <link rel="icon" href="/favicon.ico" sizes="32x32" />
          <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
          <script innerHTML={NO_FLASH_SCRIPT} />
          {assets}
        </head>
        <body>
          <div id="app">{children}</div>
          {scripts}
        </body>
      </html>
    )}
  />
));
