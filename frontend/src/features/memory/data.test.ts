import { afterEach, describe, expect, spyOn, test } from "bun:test";
import { api } from "~/lib/api";
import { auditDuplicates } from "./data";
import { remainingGroups, type Memory } from "./model";

const memory = (id: string): Memory => ({
  id,
  content: id,
  description: id,
  pinned: false,
  createdAt: "",
  updatedAt: "",
  hasEmbedding: true,
});

let restore: (() => void) | undefined;
afterEach(() => restore?.());

describe("the duplicate check", () => {
  test("a failed check rejects instead of reading as no duplicates", async () => {
    const post = spyOn(api, "post").mockRejectedValue({
      status: 503,
      detail: "embedder down",
    });
    restore = () => post.mockRestore();
    await expect(auditDuplicates()).rejects.toMatchObject({
      detail: "embedder down",
    });
  });

  test("a group with one member left is no longer a duplicate", () => {
    const groups = [{ similarity: 0.95, memories: [memory("a"), memory("b")] }];
    expect(remainingGroups(groups, new Set())).toHaveLength(1);
    expect(remainingGroups(groups, new Set(["a"]))).toHaveLength(0);
  });
});
