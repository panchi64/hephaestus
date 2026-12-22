/** Formatters for consistent, tabular, diegetic-feeling output. */

export * from "./time";

/** Fixed-decimal number as a tabular string (e.g. 42.7). */
export function num(value: number, decimals = 1): string {
  return value.toFixed(decimals);
}

/** Zero-padded integer (e.g. 0341). */
export function pad(value: number, width = 4): string {
  return Math.trunc(value).toString().padStart(width, "0");
}

/** Percent, with no decimals unless `digits` asks: a breakdown needs them to tell its
 *  smallest rows from zero. */
export function pct(value: number, digits = 0): string {
  return `${value.toFixed(digits)}%`;
}

/** A count as a magnitude (`2.2M`, `450K`, `812`). `precise` keeps the tenth above 10K,
 *  for figures that are compared with each other. */
export function compactCount(n: number, precise = false): string {
  const abs = Math.abs(n);
  if (abs < 1_000) return `${n}`;
  // Each unit is picked by the rounded figure, so none prints as 1000 of the one below.
  const thousands = (n / 1000).toFixed(!precise && abs >= 9_950 ? 0 : 1);
  if (Math.abs(Number(thousands)) < 1000) return `${thousands}K`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

/** A count in full, grouped by thousands (`12,000`). */
export function exactCount(n: number): string {
  return n.toLocaleString("en-US");
}

/** A model's context window as its vendor names it (`128K`, `200K`, `1M`). */
export function contextWindow(tokens: number): string {
  // Vendors count in thousands (128000) or in 1024s (131072); a round thousand is decimal.
  const base = tokens % 1000 === 0 ? 1000 : 1024;
  if (tokens < base) return `${tokens}`;
  const thousands = Math.round(tokens / base);
  if (thousands < 1000) return `${thousands}K`;
  return `${Number((thousands / base).toFixed(1))}M`;
}

/** A dollar amount, sign kept: cents from a dollar up, a tenth of a cent below it, since
 *  one request usually costs less than a cent. */
export function usd(value: number): string {
  const abs = Math.abs(value);
  const digits = Number(abs.toFixed(3)) >= 1 ? 2 : 3;
  return `${value < 0 ? "−" : ""}$${abs.toFixed(digits)}`;
}

/** A count and its noun, agreeing: `1 source`, `4 sources`, `0 topics`. `many` for the
 *  nouns that do not take an `s`. */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Byte size in IEC units (e.g. 11.2 GB). */
export function bytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  const shown = () => v.toFixed(i === 0 ? 0 : 1);
  while (Number(shown()) >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${shown()} ${units[i]}`;
}

/** Coordinate pair to full precision (diegetic detail). */
export function coord(lat: number, lon: number): string {
  return `${lat.toFixed(7)} ${lon.toFixed(7)}`;
}

/** A snake_case identifier in sentence case (`tool_results` → "Tool results"); `fallback`
 *  when nothing is left of the slug. */
export function sentenceCase(slug: string, fallback = slug): string {
  const words = slug.replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : fallback;
}

/** A URL's host without a leading `www.`; the raw string when it doesn't parse. */
export function hostLabel(url: string): string {
  try {
    return new URL(url).host.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** A directory as its own name and the one above it, which tells same-named folders apart.
 *  Never more, so the rail doesn't show a full path; `parent` is empty at the root. */
export function pathLabel(path: string): { parent: string; name: string } {
  const segments = path.split(/[/\\]+/).filter(Boolean);
  return {
    parent: segments.length > 1 ? segments[segments.length - 2] : "",
    name: segments[segments.length - 1] ?? path,
  };
}
