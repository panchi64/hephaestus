import { afterEach, expect, test } from "bun:test";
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

  expect(new Uint8Array(await file.arrayBuffer())).toEqual(bytes);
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

test("a restore sends the chosen file itself", () => {
  const file = new File(["{}"], "backup.json");
  const form = importForm("open sesame", file);
  expect(form.get("secret")).toBe("open sesame");
  expect((form.get("file") as File).name).toBe("backup.json");
  expect((form.get("file") as File).size).toBe(2);
});
