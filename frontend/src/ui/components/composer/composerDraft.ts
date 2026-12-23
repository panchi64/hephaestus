/* The Composer's own guarded storage, since the design system does not depend on ~/lib. A
   module apart, so the feature layer can move a draft between keys without the Composer. */

const DRAFT_PREFIX = "heph.draft.";

/** Where a key's draft is kept. `storage` is localStorage, the default. `memory` never
 *  reaches it and is lost with the page. `undecided` writes to memory and leaves whatever
 *  is stored alone, for a caller that can't yet tell which of the two the key needs.
 *  `nowhere` keeps nothing, for a key whose owner is gone. */
export type DraftHome = "storage" | "memory" | "undecided" | "nowhere";

const homes = new Map<string, DraftHome>();
const memoryPrefixes: string[] = [];
const inMemory = new Map<string, string>();

const homeOf = (key: string): DraftHome =>
  memoryPrefixes.some((prefix) => key.startsWith(prefix))
    ? "memory"
    : (homes.get(key) ?? "storage");

function readStored(key: string): string {
  try {
    return localStorage.getItem(DRAFT_PREFIX + key) ?? "";
  } catch {
    return "";
  }
}

function store(key: string, value: string): void {
  try {
    if (value) localStorage.setItem(DRAFT_PREFIX + key, value);
    else localStorage.removeItem(DRAFT_PREFIX + key);
  } catch {
    /* storage unavailable — drafts are best-effort */
  }
}

/** Choose where `key`'s draft is kept, taking the draft there with it, or dropping it for
 *  `nowhere`. `undecided` never overrides a choice already made. */
export function setDraftHome(key: string, home: DraftHome): void {
  if (home === "undecided") {
    if (!homes.has(key)) homes.set(key, home);
    return;
  }
  homes.set(key, home);
  if (home === "nowhere") {
    inMemory.delete(key);
    store(key, "");
    return;
  }
  if (home === "memory") {
    const stored = readStored(key);
    if (!stored) return;
    if (!inMemory.has(key)) inMemory.set(key, stored);
    store(key, "");
    return;
  }
  const held = inMemory.get(key);
  if (held === undefined) return;
  inMemory.delete(key);
  store(key, held);
}

/** Keep every key that starts with `prefix` in memory only, and drop what an earlier build
 *  stored under one. */
export function keepDraftsInMemory(prefix: string): void {
  memoryPrefixes.push(prefix);
  for (const key of storedDraftKeys(prefix)) store(key, "");
}

/** The keys that start with `prefix` and have a draft in localStorage. */
export function storedDraftKeys(prefix: string): string[] {
  try {
    const names = Array.from({ length: localStorage.length }, (_, i) =>
      localStorage.key(i),
    );
    return names.flatMap((name) =>
      name?.startsWith(DRAFT_PREFIX + prefix)
        ? [name.slice(DRAFT_PREFIX.length)]
        : [],
    );
  } catch {
    /* storage unavailable, so nothing was stored */
    return [];
  }
}

/** The unsent draft kept under `key`, or "" when there is none (or no storage). */
export function loadDraft(key?: string): string {
  if (!key) return "";
  const home = homeOf(key);
  if (home === "storage") return readStored(key);
  return inMemory.get(key) ?? (home === "undecided" ? readStored(key) : "");
}

/** Keep `value` under `key`; an empty value removes the entry. */
export function saveDraft(key: string, value: string): void {
  switch (homeOf(key)) {
    case "storage":
      return store(key, value);
    case "memory":
      if (value) inMemory.set(key, value);
      else inMemory.delete(key);
      return;
    case "undecided":
      // Kept even when empty: it stands over a stored draft that was cleared meanwhile.
      inMemory.set(key, value);
      return;
    case "nowhere":
  }
}

/** Carry the draft under `from` over to `to`, and clear `from`. A no-op when `from` is
 *  empty, or when `to` holds a draft already: that one is the operator's too. A draft kept
 *  in memory stays there. */
export function moveDraft(from: string, to: string): void {
  if (from === to) return;
  const text = loadDraft(from);
  if (!text.trim() || loadDraft(to)) return;
  if (homeOf(from) === "memory") setDraftHome(to, "memory");
  saveDraft(to, text);
  saveDraft(from, "");
}
