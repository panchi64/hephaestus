import { describe, expect, test } from "bun:test";
import { buildTree } from "./tree";

interface Item {
  id: string;
  parent?: string | null;
}

const tree = (...items: Item[]) =>
  buildTree(
    items,
    (i) => i.id,
    (i) => i.parent,
  );

const rows = (built: ReturnType<typeof tree>) =>
  built.walk.map(({ item, depth, root }) => [item.id, depth, root.id]);

const ids = (items: Item[]) => items.map((i) => i.id);

describe("buildTree", () => {
  test("walks depth-first, siblings in input order, wherever the parent sits", () => {
    const built = tree(
      { id: "b" },
      { id: "a2", parent: "a" },
      { id: "deep", parent: "a2" },
      { id: "a" },
      { id: "a1", parent: "a" },
    );
    expect(rows(built)).toEqual([
      ["b", 0, "b"],
      ["a", 0, "a"],
      ["a2", 1, "a"],
      ["deep", 2, "a"],
      ["a1", 1, "a"],
    ]);
    expect(ids(built.roots)).toEqual(["b", "a"]);
    expect(ids(built.childrenOf("a"))).toEqual(["a2", "a1"]);
    expect(built.childrenOf("deep")).toEqual([]);
    expect(built.byId.get("deep")?.parent).toBe("a2");
  });

  test("an item whose parent is absent, or is itself, is a root", () => {
    const built = tree(
      { id: "orphan", parent: "gone" },
      { id: "own", parent: "own" },
      { id: "none", parent: null },
    );
    expect(ids(built.roots)).toEqual(["orphan", "own", "none"]);
    expect(built.childrenOf("own")).toEqual([]);
    expect(built.childrenOf("gone")).toEqual([]);
  });

  test("a cycle is cut at its first item, which follows the other roots", () => {
    const built = tree(
      { id: "p", parent: "r" },
      { id: "q", parent: "p" },
      { id: "r", parent: "q" },
      { id: "a" },
    );
    expect(rows(built)).toEqual([
      ["a", 0, "a"],
      ["p", 0, "p"],
      ["q", 1, "p"],
      ["r", 2, "p"],
    ]);
    expect(built.childrenOf("r")).toEqual([]);
  });

  test("of two items with one id only the first is in the tree", () => {
    const built = tree(
      { id: "x" },
      { id: "x", parent: null },
      { id: "child", parent: "x" },
    );
    expect(rows(built)).toEqual([
      ["x", 0, "x"],
      ["child", 1, "x"],
    ]);
    expect(built.byId.get("x")).toBe(built.roots[0]);
  });

  test("a repeated id that points back at its own child cannot make a loop", () => {
    const built = tree(
      { id: "a" },
      { id: "b", parent: "a" },
      { id: "a", parent: "b" },
    );
    expect(rows(built)).toEqual([
      ["a", 0, "a"],
      ["b", 1, "a"],
    ]);
    expect(ids(built.childrenOf("b"))).toEqual([]);
  });

  test("an empty list is an empty tree", () => {
    const built = tree();
    expect(built.walk).toEqual([]);
    expect(built.roots).toEqual([]);
  });
});
