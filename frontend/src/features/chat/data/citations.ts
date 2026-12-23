import type { CitationWire } from "~/lib/stream";
import type { Citation } from "../model";

/** One source off the wire, for a live `citation.added` and a persisted message alike. */
export function toCitation(wire: CitationWire): Citation {
  return {
    url: wire.url,
    title: wire.title ?? undefined,
    key: wire.key,
    kind: wire.kind,
    engagement: wire.engagement,
    snippet: wire.snippet ?? undefined,
    published: wire.published ?? undefined,
    retrievedAt: wire.retrieved_at ?? undefined,
    sourceId: wire.source_id ?? undefined,
    ref: wire.ref ?? undefined,
  };
}
