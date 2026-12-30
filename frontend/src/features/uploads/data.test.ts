import { describe, expect, test } from "bun:test";
import { limited, uploadForm } from "./data";

test("a big drop uploads a few files at a time, and a failure frees its place", async () => {
  const inTurn = limited(4);
  let running = 0;
  let most = 0;
  const uploads = Array.from({ length: 40 }, (_, i) =>
    inTurn(async () => {
      most = Math.max(most, ++running);
      await Promise.resolve();
      running -= 1;
      if (i % 7 === 0) throw new Error("refused");
      return i;
    }),
  );
  const ended = await Promise.allSettled(uploads);
  expect(most).toBe(4);
  expect(ended.filter((e) => e.status === "fulfilled")).toHaveLength(34);
});

describe("the upload form", () => {
  const file = new File(["owed 3,120"], "taxes.txt", { type: "text/plain" });

  test("files a private composer's upload as private", () => {
    const form = uploadForm(file, true);
    expect(form.get("private")).toBe("true");
    expect((form.get("file") as File).name).toBe("taxes.txt");
  });

  test("leaves an ordinary composer's upload unmarked", () => {
    expect(uploadForm(file, false).has("private")).toBe(false);
  });
});
