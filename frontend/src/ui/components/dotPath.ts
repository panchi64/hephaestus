/** A dot's width, and the distance from one dot's edge to the next one's same edge. */
export const DOT = 2;
const PITCH = 3;

/** How wide or tall a run of `count` dots is, in pixels. */
export const gridSpan = (count: number): number =>
  count * PITCH - (PITCH - DOT);

/** The dots `lit` picks as one SVG path: a round-capped stroke of almost no length each,
 *  since WebKit draws nothing for one of none. */
export function dotsPath(
  cols: number,
  rows: number,
  lit: (col: number, row: number) => boolean,
): string {
  let path = "";
  for (let row = 0; row < rows; row++)
    for (let col = 0; col < cols; col++)
      if (lit(col, row))
        path += `M${col * PITCH + DOT / 2} ${row * PITCH + DOT / 2}h.01`;
  return path;
}
