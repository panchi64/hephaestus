import { createSignal, type Accessor, type Setter } from "solid-js";
import { insert, render, type JSX } from "@solidjs/web";
import { Panel } from "./Panel";
import { Lightbox } from "./Lightbox";
import { LoadingText } from "./LoadingText";
import { Reveal } from "./Reveal";
import { Text } from "../primitives/Text";
import {
  budgetedEmphases,
  diagramMermaidConfig,
  diagramThemeCss,
  emphasesInSource,
  observeDiagramTheme,
  readDiagramTheme,
  reserveSecondLine,
  showsLiteralBreak,
  styleDiagram,
  themeSignature,
  type DiagramTheme,
} from "./mermaidTheme";

// Model-authored source reaches an engine that emits markup, so two fences guard it:
// mermaid's `securityLevel: "strict"` with SVG-text labels, then `sanitize`.

type DiagramState =
  | { kind: "waiting" }
  | { kind: "drawing" }
  | { kind: "drawn"; svg: SVGSVGElement; markup: string; nodes: number }
  | { kind: "unreadable" };

interface Diagram {
  host: HTMLElement;
  source: string;
  legend: string;
  /** The fence had no closer yet — the model is still writing it. */
  partial: boolean;
  state: Accessor<DiagramState>;
  setState: Setter<DiagramState>;
  /** Theme signature of the current drawing, so a redraw can skip an unchanged theme. */
  drawnWith: string;
  dispose: () => void;
}

/** Every mounted diagram, swept on each pass. */
const live = new Set<Diagram>();

/** Rendered SVG by theme signature and source, evicted oldest-first. */
const SVG_CACHE_CAP = 60;
const svgCache = new Map<string, string>();

let themeObserverInstalled = false;
let renderSeq = 0;

/** Elements that execute or fetch. `image` and `foreignObject` count: an `<image href>`
 *  fetches on insertion, sending a request to a host a model may have read off a web page. */
const DROPPED_TAGS = new Set([
  "script",
  "foreignobject",
  "iframe",
  "object",
  "embed",
  "image",
  "audio",
  "video",
  "link",
  "meta",
  "base",
  "set",
  "animate",
  "animatemotion",
  "animatetransform",
  "handler",
]);

/** Strips what could act rather than draw. A denylist, because mermaid's vocabulary varies
 *  by diagram family and version, so an element allowlist would silently blank drawings. */
function sanitize(svg: SVGSVGElement): void {
  for (const node of Array.from(svg.querySelectorAll("*"))) {
    if (DROPPED_TAGS.has(node.localName.toLowerCase())) {
      node.remove();
      continue;
    }
    if (node.localName.toLowerCase() === "style") {
      // Only `@import` matters here — it is the one CSS construct that fetches.
      node.textContent = (node.textContent ?? "").replace(
        /@import[^;]*;?/gi,
        "",
      );
      continue;
    }
    for (const attr of Array.from(node.attributes)) {
      const name = attr.name.toLowerCase();
      if (name.startsWith("on")) {
        node.removeAttribute(attr.name);
        continue;
      }
      // A marker reference (`url(#arrow)`) and an internal anchor are the only
      // addresses a diagram legitimately holds. Anything else leaves the page.
      if (
        (name === "href" || name === "xlink:href" || name === "src") &&
        !attr.value.trim().startsWith("#")
      )
        node.removeAttribute(attr.name);
      if (name === "style" && /url\s*\(|expression\s*\(/i.test(attr.value))
        node.removeAttribute(attr.name);
    }
  }
}

/** Mermaid sizes the root in absolute px, which overflows the prose column. */
function makeResponsive(svg: SVGSVGElement): void {
  svg.removeAttribute("width");
  svg.removeAttribute("height");
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  svg.style.width = "100%";
  svg.style.maxWidth = "100%";
  svg.style.height = "auto";
  svg.style.display = "block";
}

function countNodes(svg: SVGSVGElement): number {
  return svg.querySelectorAll("g.node, g.actor-top").length;
}

// Mermaid's config is global, so concurrent renders would race over the installed theme.
let queue: Promise<unknown> = Promise.resolve();

function enqueue<T>(job: () => Promise<T>): Promise<T> {
  const next = queue.then(job, job);
  queue = next.catch(() => undefined);
  return next;
}

async function toSvgElement(markup: string): Promise<SVGSVGElement | null> {
  const parsed = new DOMParser().parseFromString(markup, "image/svg+xml");
  const root = parsed.documentElement;
  if (!root || root.nodeName === "parsererror" || root.localName !== "svg")
    return null;
  const adopted = document.importNode(root, true) as unknown as SVGSVGElement;
  sanitize(adopted);
  makeResponsive(adopted);
  return adopted;
}

/** Render `source` once, with the reserved second line, falling back to the
 *  untransformed source when the transform did not survive. */
async function drawOnce(
  source: string,
  theme: DiagramTheme,
): Promise<SVGSVGElement | null> {
  // Keep this the app's only runtime import of mermaid, so it stays in its own chunk.
  const { default: mermaid } = await import("mermaid");
  mermaid.initialize(diagramMermaidConfig(theme));
  const css = diagramThemeCss(
    theme,
    budgetedEmphases(emphasesInSource(source)),
  );

  const attempts = [reserveSecondLine(source), source];
  for (const [index, text] of attempts.entries()) {
    if (index > 0 && text === attempts[0]) break;
    try {
      const { svg } = await mermaid.render(`heph-mmd-${++renderSeq}`, text);
      const element = await toSvgElement(svg);
      if (!element) continue;
      // A transform that leaves literal markup on screen is discarded for the raw source.
      if (index === 0 && showsLiteralBreak(element)) continue;
      styleDiagram(element, css);
      return element;
    } catch {
      // Falls through to the raw source, then to the "unreadable" frame.
    }
  }
  return null;
}

async function draw(diagram: Diagram): Promise<void> {
  const theme = readDiagramTheme();
  const signature = themeSignature(theme);
  // A NUL separator, so a source can't collide the key.
  const key = `${signature}\u0000${diagram.source}`;

  const cached = svgCache.get(key);
  if (cached) {
    const element = await toSvgElement(cached);
    if (element) {
      diagram.drawnWith = signature;
      diagram.setState({
        kind: "drawn",
        svg: element,
        markup: cached,
        nodes: countNodes(element),
      });
      return;
    }
  }

  diagram.setState({ kind: "drawing" });
  const element = await enqueue(() => drawOnce(diagram.source, theme));
  if (!diagram.host.isConnected) return;
  if (!element) {
    diagram.setState({ kind: "unreadable" });
    return;
  }
  const markup = new XMLSerializer().serializeToString(element);
  svgCache.set(key, markup);
  if (svgCache.size > SVG_CACHE_CAP) {
    const oldest = svgCache.keys().next().value;
    if (oldest !== undefined && oldest !== key) svgCache.delete(oldest);
  }
  diagram.drawnWith = signature;
  diagram.setState({
    kind: "drawn",
    svg: element,
    markup,
    nodes: countNodes(element),
  });
}

function readout(state: DiagramState): JSX.Element {
  const label =
    state.kind === "drawn"
      ? `${state.nodes} ${state.nodes === 1 ? "NODE" : "NODES"}`
      : state.kind === "waiting"
        ? "RECEIVING"
        : state.kind === "drawing"
          ? "DRAWING"
          : "NOT A DIAGRAM";
  return Text({ variant: "meta", tone: "dim", children: label });
}

/** How far a small drawing is enlarged to fill the column: its 10px labels then sit at
 *  the prose's own size. */
const MAX_ENLARGEMENT = 1.5;

function body(
  state: DiagramState,
  legend: string,
  open: () => void,
): JSX.Element {
  if (state.kind === "drawn") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mx-auto block w-full cursor-zoom-in bg-transparent p-2";
    // On the button, not the SVG: the lightbox shows the same markup full size.
    const drawn = state.svg.viewBox.baseVal.width;
    if (drawn > 0) button.style.maxWidth = `${drawn * MAX_ENLARGEMENT}px`;
    button.setAttribute("aria-label", `View ${legend} full screen`);
    button.addEventListener("click", open);
    button.appendChild(state.svg);
    return button;
  }
  const holder = document.createElement("div");
  holder.className = "flex min-h-16 items-center justify-center p-2";
  // `insert`, not `appendChild`: a Solid component called as a function returns a renderable
  // that need not be a `Node` (`Text` returns a memo).
  insert(holder, () =>
    state.kind === "unreadable"
      ? Text({
          variant: "label",
          tone: "dim",
          children: "This diagram could not be drawn.",
        })
      : LoadingText({
          label: state.kind === "waiting" ? "Receiving" : "Drawing",
        }),
  );
  return holder;
}

function mount(diagram: Diagram): () => void {
  const [lightboxOpen, setLightboxOpen] = createSignal(false);
  const [objectUrl, setObjectUrl] = createSignal<string | undefined>();

  const revoke = (): void => {
    const url = objectUrl();
    if (url) URL.revokeObjectURL(url);
  };

  const release = (): void => {
    revoke();
    setObjectUrl(undefined);
  };

  const open = (): void => {
    const state = diagram.state();
    if (state.kind !== "drawn") return;
    release();
    // Shown full screen through an `<img>`, which cannot execute what it is pointed at.
    setObjectUrl(
      URL.createObjectURL(new Blob([state.markup], { type: "image/svg+xml" })),
    );
    setLightboxOpen(true);
  };

  const close = (): void => {
    setLightboxOpen(false);
    release();
  };

  const dispose = render(
    () =>
      Reveal({
        motion: "fade",
        get children() {
          return [
            Panel({
              dense: true,
              get label() {
                return diagram.legend;
              },
              get meta() {
                return readout(diagram.state());
              },
              get children() {
                return body(diagram.state(), diagram.legend, open);
              },
            }),
            Lightbox({
              get items() {
                return [{ src: objectUrl(), filename: diagram.legend }];
              },
              index: 0,
              get open() {
                return lightboxOpen();
              },
              onClose: close,
              onNavigate: () => {},
            }),
          ];
        },
      }),
    diagram.host,
  );

  return () => {
    // Runs in a component's cleanup, where writing a signal throws in dev.
    revoke();
    dispose();
  };
}

function sweep(): void {
  for (const diagram of Array.from(live))
    if (!diagram.host.isConnected) {
      live.delete(diagram);
      diagram.dispose();
    }
}

/**
 * Tears down every diagram under `root`; `Markdown` calls it on unmount, since `sweep`
 * runs only on a later pass and would leave render scopes and object URLs alive.
 */
export function disposeMermaid(root: HTMLElement): void {
  for (const diagram of Array.from(live))
    if (!diagram.host.isConnected || root.contains(diagram.host)) {
      live.delete(diagram);
      diagram.dispose();
    }
}

/** The palette is baked into each SVG as literals for the lightbox `<img>`, so a theme
 *  change is a re-render. */
function redrawAll(): void {
  const signature = themeSignature(readDiagramTheme());
  for (const diagram of live) {
    if (diagram.partial || diagram.drawnWith === signature) continue;
    void draw(diagram);
  }
}

/**
 * Draws every diagram placeholder under `root` not already mounted. Hosts are marked
 * before any async work, so the next delta can't start a second render.
 */
export function hydrateMermaid(root: HTMLElement): void {
  if (typeof document === "undefined") return;
  sweep();

  const pending = root.querySelectorAll<HTMLElement>(
    "[data-mermaid-src]:not([data-mermaid-state])",
  );
  if (pending.length === 0) return;

  if (!themeObserverInstalled) {
    themeObserverInstalled = true;
    observeDiagramTheme(redrawAll);
  }

  pending.forEach((host) => {
    host.dataset.mermaidState = "mounted";
    const partial = host.dataset.mermaidPartial !== undefined;
    const [state, setState] = createSignal<DiagramState>({
      kind: partial ? "waiting" : "drawing",
    });
    const diagram: Diagram = {
      host,
      source: host.dataset.mermaidSrc ?? "",
      legend: host.dataset.mermaidLegend?.trim() || "Diagram",
      partial,
      state,
      setState,
      drawnWith: "",
      dispose: () => {},
    };
    diagram.dispose = mount(diagram);
    live.add(diagram);
    // An unclosed fence is left unparsed, so no parse error flashes while the model writes.
    if (!partial) void draw(diagram);
  });
}
