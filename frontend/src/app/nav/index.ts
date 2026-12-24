import { DEV } from "~/lib/config";
import { AREAS, LOOSE_SURFACES, RAIL_ROWS } from "./areas";
import type { NavArea, NavItem, NavMatch } from "./types";

export { AREAS, LOOSE_SURFACES, RAIL_ROWS };
export type {
  NavArea,
  NavIndicator,
  NavItem,
  NavMatch,
  RailRow,
} from "./types";

/** The rail's rows for one slot, in declaration order. Placement only — a
 *  surface missing from every slot still exists (see `areas.ts`). */
export const railRows = (slot: "top" | "footer"): NavItem[] =>
  RAIL_ROWS.filter((r) => r.slot === slot).map((r) => r.item);

/** Every page in the nav, read from the surfaces and never the rail rows. A loose surface an
 *  area owns is skipped, so no route has two answers. */
export function flattenNav(areas: NavArea[] = AREAS): NavMatch[] {
  const owned = areas.flatMap((area) =>
    area.items.map((item) => ({ item, area })),
  );
  const hrefs = new Set(owned.map((m) => m.item.href));
  return [
    ...owned,
    ...LOOSE_SURFACES.filter((item) => !hrefs.has(item.href)).map((item) => ({
      item,
    })),
  ];
}

function matchesHref(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** Longest match wins, so a nested route doesn't land on whichever item is declared first. */
function longestMatch(
  pathname: string,
  areas: NavArea[],
): NavMatch | undefined {
  let best: NavMatch | undefined;
  let bestLen = -1;
  for (const match of flattenNav(areas)) {
    if (
      matchesHref(pathname, match.item.href) &&
      match.item.href.length > bestLen
    ) {
      best = match;
      bestLen = match.item.href.length;
    }
  }
  return best;
}

/** `undefined` when no area owns the route (`/`, `/chat`, unlisted ones): callers render a
 *  neutral state, since naming the wrong area is worse than naming none. */
export function areaForPath(
  pathname: string,
  areas: NavArea[] = AREAS,
): NavArea | undefined {
  const match = longestMatch(pathname, areas);
  if (!match && pathname !== "/" && DEV) {
    console.warn(`[nav] no area claims "${pathname}"`);
  }
  return match?.area;
}

/** The item a route sits on or under, so a detail route highlights its parent. */
export function itemForPath(
  pathname: string,
  areas: NavArea[] = AREAS,
): NavItem | undefined {
  return longestMatch(pathname, areas)?.item;
}

/** Whether the real backend serves a route; drives the NOT CONNECTED overlay. */
export function isConnectedRoute(
  pathname: string,
  areas: NavArea[] = AREAS,
): boolean {
  if (pathname === "/") return true;
  return flattenNav(areas).some(
    ({ item }) =>
      item.connected &&
      (matchesHref(pathname, item.href) ||
        item.href.startsWith(`${pathname}/`)),
  );
}
