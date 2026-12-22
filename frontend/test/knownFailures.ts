/** What the page walk (`src/app/boot.smoke.test.ts`) lets through. An entry that no longer
 *  applies fails the walk, so both lists only shrink. */

/** Pages with no read of their own, so nothing on them can fail to load. */
export const READS_NOTHING: Record<string, string> = {
  "/bench": "a synthetic thread, for profiling",
  "/dev/onboarding": "answers its own reads in the browser",
  "/no-such-page": "static",
  "settings: appearance": "kept in this browser",
  "settings: keyboard": "a fixed list",
  "settings: data": "only deletes",
};

export interface KnownFailure {
  pages: string[];
  check: string;
  reason: string;
}

export const KNOWN_FAILURES: KnownFailure[] = [];
