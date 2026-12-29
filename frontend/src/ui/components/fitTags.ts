/**
 * How many tags fit on a line, in order, leaving room for the `+N` that stands for the rest.
 *
 * @param widths Each tag's width.
 * @param gap The space between two of them.
 * @param more The width of the `+N` itself, needed only when something is left out.
 */
export function fitTags(
  widths: readonly number[],
  gap: number,
  more: number,
  available: number,
): number {
  const total = (count: number): number =>
    widths.slice(0, count).reduce((sum, width) => sum + width, 0) +
    gap * Math.max(0, count - 1);
  if (total(widths.length) <= available) return widths.length;
  let count = widths.length - 1;
  while (count > 0 && total(count) + gap + more > available) count -= 1;
  return Math.max(0, count);
}
