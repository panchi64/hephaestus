/**
 * How much each tab of the side panel says at a given width. Every tab stays on screen at
 * every width, so the strip gives up words and figures and never drops or scrolls a tab.
 */

/** From the most said to the least:
 *  - `ticks`: every name, with one mark per item where a tab has them
 *  - `names`: every name and figure
 *  - `figures`: the other tabs lose their names
 *  - `marks`: tabs keep a mark for what is wrong or new, and the figures there is room for
 *  - `glyphs`: the selected tab loses its name as well, which the bar below then says */
export type TabDetail = "ticks" | "names" | "figures" | "marks" | "glyphs";

export interface TabFace {
  label: string;
  /** The short figure beside the name. */
  figure?: string;
  /** The figure counts failures. */
  failed?: boolean;
  /** How many marks can stand in for the figure. */
  ticks?: number;
  /** A square says something in the view is new or waiting. */
  marked: boolean;
  selected: boolean;
}

const GLYPH = 14;
const GAP = 6;
const MARK = 6;
/** One character of the label and of the figure, as measured on screen: both are mono, at
 *  12px and 11px, and the smaller is hinted to a whole pixel. */
const LABEL_CHAR = 7.2;
const FIGURE_CHAR = 7;
const TICK = 10;

/** A tab's side padding and the space after it. The last two steps set tabs closer. */
const ROOMY = 16 + 4;
const TIGHT = 12;

/** Whether tabs are set edge to edge, with their marks over their glyphs. */
export const isTight = (detail: TabDetail): boolean =>
  detail === "marks" || detail === "glyphs";

export function tabWidth(face: TabFace, detail: TabDetail): number {
  const named =
    detail === "ticks" ||
    detail === "names" ||
    (detail !== "glyphs" && face.selected);
  const label = named ? GAP + face.label.length * LABEL_CHAR : 0;
  // A tight tab's mark sits over the corner of its glyph and takes no room.
  if (isTight(detail)) return TIGHT + GLYPH + label;
  const ticks = detail === "ticks" ? face.ticks : undefined;
  const figure = ticks
    ? GAP + ticks * TICK
    : face.figure
      ? GAP + face.figure.length * FIGURE_CHAR
      : 0;
  return ROOMY + GLYPH + label + figure + (face.marked ? GAP + MARK : 0);
}

const STEPS: readonly TabDetail[] = ["ticks", "names", "figures", "marks"];

const rowWidth = (faces: readonly TabFace[], detail: TabDetail): number =>
  faces.reduce((sum, face) => sum + tabWidth(face, detail), 0);

/** The most the tabs can say in `width` px. */
export const tabDetail = (
  faces: readonly TabFace[],
  width: number,
): TabDetail =>
  STEPS.find((detail) => rowWidth(faces, detail) <= width) ?? "glyphs";

/** Which tabs show their figure, by position. Once the names are gone, what room is left
 *  goes to the figures again: failures first, then in tab order. */
export function figuresShown(
  faces: readonly TabFace[],
  detail: TabDetail,
  width: number,
): boolean[] {
  if (!isTight(detail)) return faces.map(() => true);
  let spare = width - rowWidth(faces, detail);
  const kept = faces.map(() => false);
  for (const failed of [true, false])
    faces.forEach((face, i) => {
      if (!face.figure || Boolean(face.failed) !== failed) return;
      const cost = GAP + face.figure.length * FIGURE_CHAR;
      if (cost > spare) return;
      spare -= cost;
      kept[i] = true;
    });
  return kept;
}
