/** Rows of the work lane folding into the stack of bars (design §8). */

/** A place inside the fold's host, in px. */
export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface FoldScene {
  /** The positioned element the moving box is drawn in. */
  host: HTMLElement;
  /** Where the folded rows stood. */
  from: Box;
  /** The folded rows themselves, already out of the lane. */
  rows: HTMLElement[];
  /** What was under them, already in its final place. */
  below: HTMLElement | undefined;
  /** The bars they became, already in the stack. */
  marks: HTMLElement[];
}

const part = (name: string, ...children: Node[]): HTMLElement => {
  const el = document.createElement("span");
  el.className = name;
  el.append(...children);
  return el;
};

function around(marks: HTMLElement[], host: HTMLElement): Box {
  const origin = host.getBoundingClientRect();
  const rects = marks.map((mark) => mark.getBoundingClientRect());
  const left = Math.min(...rects.map((rect) => rect.left));
  const top = Math.min(...rects.map((rect) => rect.top));
  return {
    left: left - origin.left,
    top: top - origin.top,
    width: Math.max(...rects.map((rect) => rect.right)) - left,
    height: Math.max(...rects.map((rect) => rect.bottom)) - top,
  };
}

const still = (): boolean =>
  document.hidden || matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Outlines the rows, compacts them and sets them down as bars, over 300ms. The layout is
 *  final before it starts, and only paint changes. Returns what cuts it short. */
export function playFold(scene: FoldScene): () => void {
  const { host, from, rows, below, marks } = scene;
  if (still() || marks.length === 0) return () => {};
  const to = around(marks, host);
  const easing = getComputedStyle(host).getPropertyValue("--ease").trim();

  // Put back in the page, a row would play its arrival again.
  for (const row of rows) row.classList.remove("heph-fade-in");
  const words = part("heph-fold-words", ...rows);
  const fill = part("heph-fold-fill");
  const edges = ["top", "left", "right", "bottom"].map((side) =>
    part(`heph-fold-edge heph-fold-${side}`),
  );
  const box = part("heph-fold", words, fill, ...edges);
  box.setAttribute("aria-hidden", "true");
  Object.assign(box.style, {
    left: `${from.left}px`,
    top: `${from.top}px`,
    width: `${from.width}px`,
    height: `${from.height}px`,
  });
  host.append(box);

  const running: Animation[] = [];
  const play = (
    el: HTMLElement,
    frames: Keyframe[],
    start: number,
    end: number,
    fillMode: FillMode = "both",
  ): void => {
    running.push(
      el.animate(frames, {
        delay: start,
        duration: end - start,
        easing: easing || "ease-out",
        fill: fillMode,
      }),
    );
  };

  const [top, left, right, bottom] = edges;
  play(top, [{ scale: "0 1" }, { scale: "1 1" }], 0, 70);
  play(left, [{ scale: "1 0" }, { scale: "1 1" }], 0, 70);
  play(right, [{ scale: "1 0" }, { scale: "1 1" }], 40, 110);
  play(bottom, [{ scale: "0 1" }, { scale: "1 1" }], 40, 110);

  play(words, [{ opacity: 1 }, { opacity: 0 }], 80, 160);
  play(fill, [{ opacity: 0 }, { opacity: 1 }], 110, 230);
  play(
    box,
    [
      { transform: "none" },
      {
        transform: `translate(${to.left - from.left}px, ${to.top - from.top}px) scale(${to.width / from.width}, ${to.height / from.height})`,
      },
    ],
    80,
    230,
  );
  if (below)
    play(
      below,
      [{ transform: `translateY(${from.height}px)` }, { transform: "none" }],
      80,
      230,
      "backwards",
    );

  play(box, [{ opacity: 1 }, { opacity: 0 }], 210, 300);
  for (const mark of marks)
    play(
      mark,
      [
        { opacity: 0, backgroundColor: "var(--text-bright)" },
        { opacity: 1, backgroundColor: "var(--text-bright)", offset: 0.4 },
        {},
      ],
      210,
      300,
      "backwards",
    );

  const end = (): void => {
    for (const animation of running) animation.cancel();
    box.remove();
  };
  // A cancelled animation rejects, and whoever cancelled it has cleaned up.
  Promise.all(running.map(({ finished }) => finished)).then(end, () => {});
  return end;
}
