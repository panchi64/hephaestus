/**
 * Does the app actually boot?
 *
 * Every other test here is a pure function. This one spawns the real dev server
 * and loads the real page in a headless WebView, which is the only thing that
 * catches the class of break no unit test can see: a module that fails to
 * resolve, a bundler plugin that stops emitting, a worker that is not served,
 * a top-level throw during mount. All of those leave #app
 * empty while every unit test still passes. It also fails on any Solid dev
 * diagnostic raised while booting.
 *
 * It runs without the Python backend. With nothing to talk to, RequireAuth's
 * boot probe parks on its splash — which is fine, because what is being
 * asserted is that the shell mounted at all, not what it decided to show.
 *
 * Excluded from `bun run test` (it costs ~15s); `bun run test:smoke` runs it.
 */
import { expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../test/devServer";

const ORIGIN = useDevServer();

test("the SPA boots, mounts, and renders its shell", async () => {
  const wv = new Bun.WebView({ headless: true });
  try {
    await wv.navigate(`${ORIGIN}/`);

    // Solid mounting into #app is the real assertion: a resolution failure or a
    // throw during mount leaves it empty, and everything below would still be
    // true of a blank page.
    await waitFor(
      "#app to mount",
      async () =>
        Number(
          await wv.evaluate(
            "document.getElementById('app')?.childElementCount ?? 0",
          ),
        ) > 0,
      30_000,
    );

    expect(String(await wv.evaluate("document.title"))).toContain("Hephaestus");
    expect(String(await wv.evaluate("document.body.innerText"))).toContain(
      "Hephaestus",
    );

    // The no-flash theme script runs inline in the shell, ahead of the bundle.
    // If it stopped being emitted the app would still boot, just with a flash
    // of the wrong theme on every load — invisible to every other check.
    expect(
      String(
        await wv.evaluate(
          "document.documentElement.getAttribute('data-theme')",
        ),
      ),
    ).toMatch(/^(phosphor|paper)$/);

    // `src/devDiagnostics.ts` records Solid's dev diagnostics from boot. A missing bridge
    // means the dev server stopped serving Solid's development build.
    const found = String(
      await wv.evaluate(
        "JSON.stringify(globalThis.__SOLID_DIAGNOSTICS__?.end().diagnostics.map((d) => `${d.message} in ${(d.ownerPath ?? []).join(' › ') || 'an unnamed scope'}`) ?? null)",
      ),
    );
    expect(found, "the dev server serves Solid's development build").not.toBe(
      "null",
    );
    expect(JSON.parse(found)).toEqual([]);
  } finally {
    wv.close();
  }
}, 120_000);
