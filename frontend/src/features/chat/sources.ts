import { parseInstant } from "~/lib/format";
import { ENGAGEMENT_ORDER, type Citation } from "./model";

type Sighting = Pick<
  Citation,
  "title" | "snippet" | "published" | "retrievedAt" | "engagement"
>;

/** The later of two ISO stamps; an absent or unparseable one never wins. */
export function laterOf(a: string | undefined, b: string | undefined) {
  if (!a) return b;
  if (!b) return a;
  const ta = parseInstant(a);
  const tb = parseInstant(b);
  if (Number.isNaN(ta)) return b;
  if (Number.isNaN(tb)) return a;
  return tb > ta ? b : a;
}

/** Two sightings of one source: the first known text, the higher rung and the later
 *  read time. Mirrors `fold` in the backend's `core/citations.py`. */
export function foldSighting<T extends Sighting>(into: T, next: Sighting): T {
  const stronger =
    ENGAGEMENT_ORDER[next.engagement] > ENGAGEMENT_ORDER[into.engagement];
  return {
    ...into,
    title: into.title || next.title,
    snippet: into.snippet || next.snippet,
    published: into.published || next.published,
    engagement: stronger ? next.engagement : into.engagement,
    retrievedAt: laterOf(into.retrievedAt, next.retrievedAt),
  };
}

/** One item of each source, by the name the Knowledge base gives the source. */
const ORIGIN_NAMES: Record<string, string> = {
  "surf-conversations": "Thread",
  "surf-memory": "Memory",
  "surf-reports": "Sub-agent report",
  "surf-summaries": "Work summary",
  "surf-uploads": "Upload",
};

/** A long hex or UUID, with or without a chunk suffix. */
export function isRawId(text: string): boolean {
  return /^[0-9a-f-]{16,}([#:]\w+)?$/i.test(text);
}

/** Where a passage came from, in words; a folder's source id is not one. */
export function originName(sourceId: string | undefined): string {
  if (!sourceId || isRawId(sourceId)) return "Your files";
  const surface = /^surf-(.+)$/.exec(sourceId)?.[1];
  if (!surface) return "Your files";
  return ORIGIN_NAMES[sourceId] ?? surface[0].toUpperCase() + surface.slice(1);
}

/** A passage's title, or where it came from when the title is only an id. */
export function passageName(
  title: string | undefined,
  sourceId: string | undefined,
): string {
  return title && !isRawId(title) ? title : originName(sourceId);
}
