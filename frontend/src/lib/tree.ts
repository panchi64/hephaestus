export interface TreeRow<T> {
  item: T;
  /** 0 for a root. */
  depth: number;
  /** The root it hangs from, itself for a root. */
  root: T;
}

export interface Tree<T> {
  byId: ReadonlyMap<string, T>;
  /** Direct children, in input order. */
  childrenOf: (id: string) => T[];
  roots: T[];
  /** Every item once, depth-first, each directly beneath its parent. */
  walk: TreeRow<T>[];
}

/**
 * Nests a flat list by parent id, keeping input order among siblings.
 *
 * An item whose parent isn't in the list, or is itself, is a root. A parent cycle is cut at
 * its first item in the list, which becomes a root after the others, so `childrenOf` can
 * always be followed to an end.
 *
 * @param listed - The flat list, in any order.
 * @param idOf - An item's id. When two items share one, only the first is in the tree.
 * @param parentOf - The id of an item's parent, if it has one.
 */
export function buildTree<T>(
  listed: readonly T[],
  idOf: (item: T) => string,
  parentOf: (item: T) => string | null | undefined,
): Tree<T> {
  const byId = new Map<string, T>();
  for (const item of listed)
    if (!byId.has(idOf(item))) byId.set(idOf(item), item);
  const items = listed.filter((item) => byId.get(idOf(item)) === item);

  const claimed = new Map<string, T[]>();
  const top: T[] = [];
  for (const item of items) {
    const parent = parentOf(item);
    if (parent && parent !== idOf(item) && byId.has(parent)) {
      const siblings = claimed.get(parent);
      if (siblings) siblings.push(item);
      else claimed.set(parent, [item]);
    } else top.push(item);
  }

  const children = new Map<string, T[]>();
  const roots: T[] = [];
  const walk: TreeRow<T>[] = [];
  const seen = new Set<T>();
  const place = (item: T, depth: number, root: T): void => {
    seen.add(item);
    walk.push({ item, depth, root });
    const id = idOf(item);
    if (children.has(id)) return;
    const own = (claimed.get(id) ?? []).filter((child) => !seen.has(child));
    children.set(id, own);
    for (const child of own) place(child, depth + 1, root);
  };
  // `top` first, then whatever only a cycle leads to.
  for (const item of [...top, ...items]) {
    if (seen.has(item)) continue;
    roots.push(item);
    place(item, 0, item);
  }

  return { byId, childrenOf: (id) => children.get(id) ?? [], roots, walk };
}
