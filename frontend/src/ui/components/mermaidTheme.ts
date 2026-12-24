import type { InitializeConfig } from "mermaid";
import {
  contrastRatio,
  normalizeHex,
  relativeLuminance,
} from "../theme/contrast";

// Mermaid takes literal colours and the lightbox `<img>` inherits none, so each is read off
// `<html>`. Caution is a tint and alert a solid fill, so severity separates on luminance.

/** Ink's shipped values, used only when a property is missing or unparseable. */
const FALLBACK = {
  bg: "#0a0a0a",
  page: "#000000",
  node: "#161616",
  line: "#212121",
  lineStrong: "#333333",
  edge: "#6e6e6e",
  edgeText: "#a8a8a8",
  nodeText: "#ffffff",
  accent: "#34d67f",
  warn: "#f2a93b",
  alert: "#ff5c5c",
} as const;

const MONO_STACK = `"JetBrains Mono", ui-monospace, "SFMono-Regular", monospace`;

/** One diagram's palette: literal `#rrggbb`, theme and operator overrides applied. */
export interface DiagramTheme {
  /** The ground a diagram sits on — the panel's body. */
  bg: string;
  /** The page behind that, for a label that has to punch out of a filled node. */
  page: string;
  /** Node fill. */
  node: string;
  /** Node label. */
  nodeText: string;
  /** Edge stroke and arrowhead. Content, not a border — see `EDGE_WIDTH`. */
  edge: string;
  /** Edge label. */
  edgeText: string;
  /** Hairline rules: a subgraph's boundary. */
  line: string;
  /** The emphasized neutral fill a demoted accent falls back to. */
  lineStrong: string;
  /** The signature accent. */
  accent: string;
  warn: string;
  alert: string;
  /** Measured from the page colour, not the theme's name; mermaid derives values from it. */
  dark: boolean;
}

/** Edges are content, drawn in `mark-dim` (3:1, see `contrast.test.ts`): at `line` they
 *  vanish into a subgraph's frame and the arrowheads are illegible. */
export const EDGE_WIDTH = "1.5px";

/** The token pairs legibility rests on, checked by `contrast.test.ts` in both themes:
 *  3:1 for edges (WCAG 1.4.11), 4.5:1 for labels (1.4.3). */
export interface DiagramContrastPair {
  /** What is being measured, for the failure message. */
  what: string;
  /** Foreground token name, without the leading `--`. */
  fg: string;
  /** Background token name, without the leading `--`. */
  bg: string;
  floor: number;
}

export const DIAGRAM_CONTRAST_PAIRS: readonly DiagramContrastPair[] = [
  { what: "edge over the group body", fg: "mark-dim", bg: "surface", floor: 3 },
  {
    what: "edge crossing a node",
    fg: "mark-dim",
    bg: "surface-raised",
    floor: 3,
  },
  {
    what: "node label",
    fg: "text-bright",
    bg: "surface-raised",
    floor: 4.5,
  },
  { what: "edge label", fg: "text", bg: "surface", floor: 4.5 },
  {
    what: "label on a demoted-severity node",
    fg: "text-bright",
    bg: "line-strong",
    floor: 4.5,
  },
];

/** The warn hue's share of a caution tint, low enough to stay distinct from solid alert. */
export const CAUTION_TINT = 0.22;

/** One sRGB channel, linearized (WCAG's transfer function, same as `contrast`). */
function toLinear(channel: number): number {
  const c = channel / 255;
  return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

function toSrgb(linear: number): number {
  const c =
    linear <= 0.0031308
      ? linear * 12.92
      : 1.055 * Math.pow(linear, 1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(c * 255)));
}

function channels(hex: string): [number, number, number] | null {
  const n = normalizeHex(hex);
  if (!n) return null;
  return [
    parseInt(n.slice(1, 3), 16),
    parseInt(n.slice(3, 5), 16),
    parseInt(n.slice(5, 7), 16),
  ];
}

/**
 * Mixes two colours in linear light (a gamma-space average muddies tints), keeping
 * `weight` (0–1) of `a`. Returns a literal for mermaid, or `b` if either isn't a colour.
 */
export function mixHex(a: string, b: string, weight: number): string {
  const ca = channels(a);
  const cb = channels(b);
  if (!ca || !cb) return normalizeHex(b) ?? FALLBACK.node;
  const w = Math.max(0, Math.min(1, weight));
  const out = ca.map((channel, i) =>
    toSrgb(toLinear(channel) * w + toLinear(cb[i]) * (1 - w)),
  );
  return `#${out.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

/** The most legible of `candidates` on `fill`. Measured, since the answer for a severity
 *  fill flips between themes and operator overrides. */
export function legibleOn(fill: string, candidates: readonly string[]): string {
  let best = candidates[0];
  let bestRatio = -1;
  for (const candidate of candidates) {
    const ratio = contrastRatio(candidate, fill) ?? 0;
    if (ratio > bestRatio) {
      bestRatio = ratio;
      best = candidate;
    }
  }
  return best;
}

function readHex(
  styles: CSSStyleDeclaration,
  property: string,
  fallback: string,
): string {
  return normalizeHex(styles.getPropertyValue(property).trim()) ?? fallback;
}

/** Reads the live palette off `<html>`, where `data-theme` and the operator's override
 *  sheet have both resolved. */
export function readDiagramTheme(): DiagramTheme {
  if (typeof document === "undefined")
    return {
      bg: FALLBACK.bg,
      page: FALLBACK.page,
      node: FALLBACK.node,
      nodeText: FALLBACK.nodeText,
      edge: FALLBACK.edge,
      edgeText: FALLBACK.edgeText,
      line: FALLBACK.line,
      lineStrong: FALLBACK.lineStrong,
      accent: FALLBACK.accent,
      warn: FALLBACK.warn,
      alert: FALLBACK.alert,
      dark: true,
    };
  const styles = getComputedStyle(document.documentElement);
  const page = readHex(styles, "--bg", FALLBACK.page);
  return {
    bg: readHex(styles, "--surface", FALLBACK.bg),
    page,
    node: readHex(styles, "--surface-raised", FALLBACK.node),
    nodeText: readHex(styles, "--text-bright", FALLBACK.nodeText),
    edge: readHex(styles, "--mark-dim", FALLBACK.edge),
    edgeText: readHex(styles, "--text", FALLBACK.edgeText),
    line: readHex(styles, "--line", FALLBACK.line),
    lineStrong: readHex(styles, "--line-strong", FALLBACK.lineStrong),
    accent: readHex(styles, "--accent", FALLBACK.accent),
    warn: readHex(styles, "--accent-warn", FALLBACK.warn),
    alert: readHex(styles, "--accent-alert", FALLBACK.alert),
    dark: (relativeLuminance(page) ?? 0) < 0.5,
  };
}

/** A cache key that changes whenever anything a diagram is drawn with does. */
export function themeSignature(theme: DiagramTheme): string {
  return [
    theme.bg,
    theme.page,
    theme.node,
    theme.nodeText,
    theme.edge,
    theme.edgeText,
    theme.line,
    theme.lineStrong,
    theme.accent,
    theme.warn,
    theme.alert,
    theme.dark ? "dark" : "light",
  ].join("/");
}

/** Node emphases in rank order (§10.15). `focus` is last, so it is the one dropped when a
 *  diagram would show three accent hues. */
export const DIAGRAM_EMPHASES = ["alert", "caution", "focus"] as const;
export type DiagramEmphasis = (typeof DIAGRAM_EMPHASES)[number];

/** The emphases in `present` that fit the two-accent budget; the rest still render
 *  emphasized, in `line-strong`. */
export function budgetedEmphases(
  present: Iterable<string>,
): Set<DiagramEmphasis> {
  const wanted = new Set(present);
  const kept = new Set<DiagramEmphasis>();
  for (const emphasis of DIAGRAM_EMPHASES) {
    if (kept.size >= 2) break;
    if (wanted.has(emphasis)) kept.add(emphasis);
  }
  return kept;
}

/** Class names a source attaches, inline (`:::alert`) or by `class` statement. Read from
 *  the source because the budget is decided before rendering. */
export function emphasesInSource(source: string): Set<string> {
  const found = new Set<string>();
  for (const match of source.matchAll(/:::\s*([A-Za-z_][\w-]*)/g))
    found.add(match[1]);
  for (const match of source.matchAll(
    /^[ \t]*class[ \t]+[^\n]*?[ \t]+([A-Za-z_][\w-]*)[ \t]*$/gm,
  ))
    found.add(match[1]);
  return found;
}

/** JetBrains Mono's advance plus `plate`'s tracking, in ems. */
const LABEL_ADVANCE = 0.6 + 0.16;

/** CJK, Hangul, fullwidth forms and emoji, which a fallback font draws 1em wide. */
const WIDE =
  /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\uff00-\uff60]|\p{Extended_Pictographic}/u;

/** Label widths as `diagramThemeCss` sets them. Mermaid sizes its boxes before that
 *  sheet applies, so its own measurer misses the tracking and long labels overflow. */
export const labelMeasurer: NonNullable<InitializeConfig["measurer"]> = {
  id: "heph-label",
  width: (text, font) => {
    let ems = 0;
    for (const char of text) ems += WIDE.test(char) ? 1.16 : LABEL_ADVANCE;
    return ems * font.size;
  },
  metrics: (font) => ({
    ascent: 1.02 * font.size,
    descent: 0.3 * font.size,
    lineHeight: 1.32 * font.size,
  }),
};

/** Mermaid's own config, minus the theme values (see `mermaidThemeVariables`). */
export function diagramMermaidConfig(theme: DiagramTheme): InitializeConfig {
  return {
    startOnLoad: false,
    // The model authors the source; `strict` refuses click bindings and unsafe links.
    securityLevel: "strict",
    measurer: labelMeasurer,
    // Otherwise a parse failure appends mermaid's error diagram to the page.
    suppressErrorRendering: true,
    theme: "base",
    darkMode: theme.dark,
    fontFamily: MONO_STACK,
    themeVariables: mermaidThemeVariables(theme),
    flowchart: {
      useMaxWidth: true,
      curve: "linear",
      padding: 10,
      nodeSpacing: 44,
      rankSpacing: 52,
    },
    sequence: { useMaxWidth: true, mirrorActors: false },
    er: { useMaxWidth: true },
    class: { useMaxWidth: true },
    state: { useMaxWidth: true },
    gantt: { useMaxWidth: true },
  };
}

/** `themeVariables` for mermaid's `base` theme; the repetition is mermaid's API. */
export function mermaidThemeVariables(
  theme: DiagramTheme,
): Record<string, string> {
  return {
    darkMode: String(theme.dark),
    background: theme.bg,
    fontFamily: MONO_STACK,
    fontSize: "10px",

    primaryColor: theme.node,
    primaryBorderColor: theme.node,
    primaryTextColor: theme.nodeText,
    secondaryColor: theme.node,
    secondaryBorderColor: theme.node,
    secondaryTextColor: theme.nodeText,
    tertiaryColor: theme.bg,
    tertiaryBorderColor: theme.line,
    tertiaryTextColor: theme.edgeText,

    mainBkg: theme.node,
    nodeBorder: theme.node,
    nodeTextColor: theme.nodeText,
    textColor: theme.edgeText,
    titleColor: theme.nodeText,
    labelColor: theme.nodeText,

    lineColor: theme.edge,
    edgeLabelBackground: theme.bg,

    clusterBkg: theme.bg,
    clusterBorder: theme.line,

    // Sequence diagrams.
    actorBkg: theme.node,
    actorBorder: theme.node,
    actorTextColor: theme.nodeText,
    actorLineColor: theme.edge,
    signalColor: theme.edge,
    signalTextColor: theme.edgeText,
    labelBoxBkgColor: theme.node,
    labelBoxBorderColor: theme.node,
    labelTextColor: theme.nodeText,
    loopTextColor: theme.edgeText,
    noteBkgColor: theme.node,
    noteBorderColor: theme.node,
    noteTextColor: theme.nodeText,
    sequenceNumberColor: theme.page,

    // State / class diagrams.
    transitionColor: theme.edge,
    transitionLabelColor: theme.edgeText,
    stateBkg: theme.node,
    altBackground: theme.bg,
    compositeBackground: theme.bg,
    compositeTitleBackground: theme.bg,
    compositeBorder: theme.line,
    classText: theme.nodeText,

    // Mermaid wants an error palette even with its error diagram suppressed.
    errorBkgColor: theme.node,
    errorTextColor: theme.edgeText,
  };
}

/** The stylesheet a drawn diagram carries, for what `themeVariables` can't say (stroke,
 *  type, edge width). A class outside `emphases` is filled `line-strong`. */
export function diagramThemeCss(
  theme: DiagramTheme,
  emphases: ReadonlySet<DiagramEmphasis>,
): string {
  const caution = mixHex(theme.warn, theme.node, CAUTION_TINT);
  const onAlert = legibleOn(theme.alert, [theme.page, theme.nodeText]);
  const onAccent = legibleOn(theme.accent, [theme.page, theme.nodeText]);
  const neutral = theme.lineStrong;
  const onNeutral = legibleOn(neutral, [theme.page, theme.nodeText]);

  const emphasis = (
    name: DiagramEmphasis,
    fill: string,
    label: string,
  ): string => {
    const budgeted = emphases.has(name);
    const bg = budgeted ? fill : neutral;
    const fg = budgeted ? label : onNeutral;
    return `
.node.${name} rect,
.node.${name} circle,
.node.${name} ellipse,
.node.${name} polygon,
.node.${name} path { fill: ${bg} !important; stroke: none !important; }
.node.${name} text { fill: ${fg} !important; }`;
  };

  return `
/* EVERY declaration in here is !important, and that is a decision rather than
   sloppiness. Mermaid styles its output with presentation attributes and with
   inline style attributes a diagram's own style statements add, and the inline
   ones win against any selector that can be written. This sheet is a system
   overriding a foreign widget wholesale, and a rule here that loses silently is
   a node rendered in mermaid's palette. */

/* A node is a surface, not a box: no stroke at any size, and no drop shadow.

   Every selector here ends in an ELEMENT, never in one of mermaid's own class
   names. With everything !important the winner is decided on specificity, and a
   three-class selector in this block would quietly outrank the two-class
   severity rules at the bottom — which is exactly how an alert node renders in
   the ordinary node fill. */
.node rect,
.node circle,
.node ellipse,
.node polygon,
.node path,
rect.actor,
rect.note {
  fill: ${theme.node} !important;
  stroke: none !important;
  filter: none !important;
}

/* The rules between a table's or a class's rows are one closed path drawn over
   the text, so it takes no fill. Three classes, to outrank the severity fills. */
.nodes .node path.divider {
  fill: none !important;
  stroke: ${theme.line} !important;
  stroke-width: 1px !important;
}

/* Node labels are identifiers naming a region -- the plate step: 10px mono,
   500, uppercase, +0.16em. */
.node text,
.node text tspan,
text.actor,
text.actor tspan,
.noteText,
.noteText tspan {
  font-family: ${MONO_STACK} !important;
  font-size: 10px !important;
  font-weight: 500 !important;
  letter-spacing: 0.16em !important;
  text-transform: uppercase !important;
  fill: ${theme.nodeText} !important;
}

/* An edge label reports a condition -- the meta step: 11px mono, 500,
   uppercase, +0.08em, and at the text token rather than text-dim because it is
   the one piece of type in here small enough to need the headroom. */
.edgeLabel,
.edgeLabel *,
.messageText,
.messageText tspan,
.loopText,
.loopText tspan,
.cluster text,
.cluster text tspan {
  font-family: ${MONO_STACK} !important;
  font-size: 11px !important;
  font-weight: 500 !important;
  letter-spacing: 0.08em !important;
  text-transform: uppercase !important;
  fill: ${theme.edgeText} !important;
  color: ${theme.edgeText} !important;
}
/* The plate behind an edge label, so an edge passing under it does not read
   through the type. It is the group's own ground, not a third surface. */
.edgeLabel rect {
  fill: ${theme.bg} !important;
  stroke: none !important;
}

/* Edges are content. 1.5px mark-dim, solid arrowheads. */
.flowchart-link,
.messageLine0,
.messageLine1,
.transition,
.relation,
.actor-line,
.edge-thickness-normal,
.edge-thickness-thick {
  stroke: ${theme.edge} !important;
  stroke-width: ${EDGE_WIDTH} !important;
  fill: none !important;
  filter: none !important;
}
.marker,
.marker path {
  fill: ${theme.edge} !important;
  stroke: ${theme.edge} !important;
  stroke-width: 1px !important;
}
/* A crow's foot is drawn in open strokes; filled, it reads as a blob. */
.relationshipLine .marker path { fill: none !important; }
.relationshipLine .marker circle {
  fill: ${theme.bg} !important;
  stroke: ${theme.edge} !important;
}

/* A subgraph is a region, so it takes the hairline a region takes. */
.cluster rect,
.cluster polygon {
  fill: ${theme.bg} !important;
  stroke: ${theme.line} !important;
  stroke-width: 1px !important;
  filter: none !important;
}
.cluster text,
.cluster text tspan { fill: ${theme.edge} !important; }
${emphasis("alert", theme.alert, onAlert)}
${emphasis("caution", caution, theme.nodeText)}
${emphasis("focus", theme.accent, onAccent)}
`;
}

/** Put `css` inside `svg`, scoped to it by id: a `<style>` in an inline SVG otherwise
 *  applies to the whole document. Inside, so the lightbox's `<img>` copy keeps it. */
export function styleDiagram(svg: SVGSVGElement, css: string): void {
  const style = document.createElementNS("http://www.w3.org/2000/svg", "style");
  style.textContent = `#${svg.id} {${css}}`;
  svg.append(style);
}

/** Lines that are statements about the diagram rather than nodes in it. */
const NOT_A_NODE_LINE =
  /^[ \t]*(?:%%|---|classDef\b|class\b|style\b|linkStyle\b|click\b|direction\b|subgraph\b|end\b|graph\b|flowchart\b)/;

// Two-character brackets come first so `[[` pairs with `]]`; an id can't end in `-`, or
// `A-->B[x]` matches `A--`; quoted labels come first so `>` and `|` survive.
const NODE_LABEL =
  /\b([A-Za-z0-9_](?:[\w-]*[A-Za-z0-9_])?)(\[\[|\(\(|\[\(|\[\/|\[\\|\{\{|\[|\(|\{|>)("(?:[^"\\]|\\.)*"|[^\])}>|\n]*?)(\]\]|\)\)|\)\]|\/\]|\\\]|\}\}|\]|\)|\})/g;

// A literal no-break space: in an SVG `<text>` label, `&nbsp;` shows as six characters.
const RESERVED_LINE = " ";

/**
 * Reserves a second line on every flowchart node, so one gaining a reason mid-run doesn't
 * resize the layout. `drawOnce` falls back to the original source if this doesn't render.
 */
export function reserveSecondLine(source: string): string {
  const firstLine = source
    .split("\n")
    .map((l) => l.trim())
    .find((l) => l && !l.startsWith("%%"));
  if (!firstLine || !/^(?:flowchart|graph)\b/.test(firstLine)) return source;

  return source
    .split("\n")
    .map((line) => {
      if (NOT_A_NODE_LINE.test(line)) return line;
      return line.replace(
        NODE_LABEL,
        (whole, id: string, open: string, label: string, close: string) => {
          const quoted = label.startsWith('"') && label.endsWith('"');
          const inner = quoted ? label.slice(1, -1) : label;
          if (!inner.trim()) return whole;
          if (inner.includes("<br")) return whole;
          // An unquoted label holding a quote can't be re-quoted without changing it.
          if (!quoted && inner.includes('"')) return whole;
          return `${id}${open}"${inner}<br/>${RESERVED_LINE}"${close}`;
        },
      );
    })
    .join("\n");
}

/** A literal `<br` on screen means the line break was taken as text. */
export function showsLiteralBreak(svg: SVGSVGElement): boolean {
  return (svg.textContent ?? "").includes("<br");
}

/** Calls `onChange` when `data-theme` on `<html>` changes; returns the disconnect. */
export function observeDiagramTheme(onChange: () => void): () => void {
  if (
    typeof MutationObserver === "undefined" ||
    typeof document === "undefined"
  )
    return () => {};
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
  return () => observer.disconnect();
}
