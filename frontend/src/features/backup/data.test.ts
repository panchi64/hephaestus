import { afterEach, expect, test } from "bun:test";
import { pinRequest, settlePin } from "~/features/private/store";
import { exportBackup, importForm } from "./data";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Answers every request with `response`, recording what was asked. */
function answer(response: Response): Request[] {
  const asked: Request[] = [];
  globalThis.fetch = Object.assign(
    (input: string | URL | Request, init?: RequestInit) => {
      asked.push(new Request(input, init));
      return Promise.resolve(response);
    },
    { preconnect: realFetch.preconnect },
  );
  return asked;
}

test("the export is saved byte for byte, with the passphrase only in the body", async () => {
  const bytes = new Uint8Array([123, 0, 255, 125]);
  const asked = answer(new Response(bytes));

  const file = await exportBackup("open sesame", ["threads"]);

  expect(new Uint8Array(await file!.arrayBuffer())).toEqual(bytes);
  const [request] = asked;
  expect(request.url).not.toContain("sesame");
  expect(JSON.stringify([...request.headers])).not.toContain("sesame");
  expect(await request.json()).toEqual({
    secret: "open sesame",
    include: ["threads"],
  });
});

test("a refused export carries the backend's reason", async () => {
  answer(Response.json({ detail: "Leave out Uploads." }, { status: 413 }));
  expect(exportBackup("x", [])).rejects.toEqual({
    status: 413,
    detail: "Leave out Uploads.",
  });
});

/** A backend whose Private area is locked until `state.unlocked`; counts export attempts. */
function lockedBackend(pinSet: boolean) {
  const state = { unlocked: false, exports: 0 };
  globalThis.fetch = Object.assign(
    (input: string | URL | Request) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.endsWith("/private/status"))
        return Promise.resolve(
          Response.json({
            pin_set: pinSet,
            unlocked: state.unlocked,
            relock_at: null,
            relock_minutes: 15,
          }),
        );
      state.exports += 1;
      return Promise.resolve(
        state.unlocked
          ? new Response("file")
          : Response.json({ detail: "private_locked" }, { status: 403 }),
      );
    },
    { preconnect: realFetch.preconnect },
  );
  return state;
}

async function prompted(): Promise<void> {
  for (let i = 0; i < 100 && !pinRequest(); i++) await Bun.sleep(1);
}

test.each([
  [true, "unlock"],
  [false, "set"],
] as const)(
  "a locked area asks for the PIN (set: %p), then exports what was asked",
  async (pinSet, mode) => {
    const backend = lockedBackend(pinSet);
    const exporting = exportBackup("x", ["threads"]);
    await prompted();
    expect(pinRequest()?.mode).toBe(mode);

    backend.unlocked = true;
    settlePin(true);

    expect(await (await exporting)?.text()).toBe("file");
    expect(backend.exports).toBe(2);
  },
);

test("dismissing the PIN prompt ends the export without an error or a retry", async () => {
  const backend = lockedBackend(true);
  const exporting = exportBackup("x", ["threads"]);
  await prompted();
  settlePin(false);
  expect(await exporting).toBeUndefined();
  expect(backend.exports).toBe(1);
});

test("a restore sends the chosen file itself", () => {
  const file = new File(["{}"], "backup.json");
  const form = importForm("open sesame", file);
  expect(form.get("secret")).toBe("open sesame");
  expect((form.get("file") as File).name).toBe("backup.json");
  expect((form.get("file") as File).size).toBe(2);
});
