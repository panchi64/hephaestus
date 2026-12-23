/** Functions that run in the page. `inPage` sends each as source, so none may use anything
 *  declared outside itself. */

export interface Finding {
  check:
    | "failed read"
    | "reason left out"
    | "sideways scroll"
    | "overlap"
    | "current row out of view"
    | "strips out of line"
    | "two primary buttons";
  detail: string;
}

/** Runs `probe` in the page. */
export function inPage<Args extends unknown[], Result>(
  view: Bun.WebView,
  probe: (...args: Args) => Result,
  ...args: Args
): Promise<Awaited<Result>> {
  return view.evaluate<Awaited<Result>>(
    `(${probe.toString()})(...${JSON.stringify(args)})`,
  );
}

/** The words in `region` and where everything in it sits, or "" while it isn't on screen or
 *  something is still animating. Equal pictures in a row mean nothing is arriving or moving. */
export function picture(region: string): string {
  const root = document.querySelector<HTMLElement>(region);
  const animating = document
    .getAnimations()
    .some(
      ({ playState, effect }) =>
        playState === "running" &&
        effect?.getComputedTiming().endTime !== Infinity,
    );
  if (!root || animating) return "";
  // An ellipsis steps for as long as it is on screen.
  const boxes = [...root.querySelectorAll(":not([aria-hidden])")].map((el) => {
    const { x, y, width, height } = el.getBoundingClientRect();
    return [x, y, width, height].map(Math.round).join();
  });
  return `${root.innerText.replaceAll(/[.…]/g, "")}${boxes.join(" ")}`;
}

/** What in `region` hides that its reads failed: nothing offers Retry, or some of it still
 *  loads, looks empty or counts zero. An error also has to give `reason`, the backend's
 *  own words. */
export function failedReads(region: string, reason: string): Finding[] {
  const root = document.querySelector<HTMLElement>(region);
  if (!root) return [{ check: "failed read", detail: "nothing on screen" }];
  const shown = (selector: string): HTMLElement[] =>
    [...root.querySelectorAll<HTMLElement>(selector)].filter((el) =>
      el.checkVisibility({ opacityProperty: true, visibilityProperty: true }),
    );
  const found: string[] = [];
  if (!shown('[data-read="error"] button').length)
    found.push("no error with Retry");
  for (const el of shown('[data-read="loading"], [data-read="empty"]'))
    found.push(`${el.dataset.read}: ${el.innerText.trim().split("\n")[0]}`);
  for (const el of shown("*"))
    if (!el.childElementCount && /^0(?![\d.:])/.test(el.textContent.trim()))
      found.push(
        `zero: ${el.parentElement?.innerText.trim().replaceAll(/\s+/g, " ")}`,
      );
  return [
    ...found.map((detail): Finding => ({ check: "failed read", detail })),
    ...shown('[data-read="error"]')
      .filter((el) => !el.innerText.includes(reason))
      .map((el): Finding => ({
        check: "reason left out",
        detail: el.innerText.trim().replaceAll(/\s+/g, " "),
      })),
  ];
}

/** What breaks the console's layout: top strips (`data-strip`) of the columns around
 *  `region` whose rules don't meet, and more than one primary button in `region`. Below
 *  768px columns take turns and a strip may wrap, so only the buttons are counted. */
export function brokenConsole(region: string): Finding[] {
  const root = document.querySelector<HTMLElement>(region);
  if (!root) return [];
  const found: Finding[] = [];
  const dialog = root.closest("[role=dialog]");
  const strips = [...document.querySelectorAll<HTMLElement>("[data-strip]")]
    .filter((el) => el.closest("[role=dialog]") === dialog)
    .filter((el) => el.checkVisibility())
    .map((el) => Math.round(el.getBoundingClientRect().bottom * 2) / 2);
  if (window.innerWidth >= 768 && new Set(strips).size > 1)
    found.push({
      check: "strips out of line",
      detail: `they end at ${strips.join(", ")}px`,
    });
  const primary = [
    ...root.querySelectorAll<HTMLElement>("[data-primary]"),
  ].filter((el) => el.checkVisibility());
  if (primary.length > 1)
    found.push({
      check: "two primary buttons",
      detail: primary.map((el) => el.innerText.trim()).join(", "),
    });
  return found;
}

/**
 * What in `region` scrolls sideways, is cut off at the window's edge, or sits on top of
 * something else, and a navigation list that has its current row scrolled out of sight.
 *
 * A `pre` and anything with the class `overflow-x-auto` scroll sideways on purpose. Two
 * controls overlap when the parts of them that can be seen share more than 2px both ways,
 * neither holds the other, and they are in the same layer. A layer is the nearest box taken
 * out of the flow (absolute, fixed or sticky): a clear button in a search field, a badge or
 * a menu is in a layer of its own, and is meant to lie on top.
 */
export function brokenLayout(region: string): Finding[] {
  const root = document.querySelector<HTMLElement>(region);
  if (!root) return [];
  const name = (el: Element): string =>
    `<${el.tagName.toLowerCase()}> ${(
      el.getAttribute("aria-label") ||
      el.getAttribute("placeholder") ||
      el.textContent ||
      el.className
    )
      .toString()
      .trim()
      .slice(0, 40)}`;
  const found: Finding[] = [];
  const sideways = (detail: string): unknown =>
    found.push({ check: "sideways scroll", detail });

  const page = document.documentElement;
  if (page.scrollWidth > page.clientWidth + 1) sideways("the page");
  for (const el of [root, ...root.querySelectorAll<HTMLElement>("*")]) {
    if (el.scrollWidth <= el.clientWidth + 1) continue;
    if (el.closest("pre, .overflow-x-auto")) continue;
    if (/auto|scroll/.test(getComputedStyle(el).overflowX))
      sideways(`${name(el)} by ${el.scrollWidth - el.clientWidth}px`);
  }

  interface Box {
    left: number;
    top: number;
    right: number;
    bottom: number;
  }
  const meet = (a: Box, b: Box): Box => ({
    left: Math.max(a.left, b.left),
    top: Math.max(a.top, b.top),
    right: Math.min(a.right, b.right),
    bottom: Math.min(a.bottom, b.bottom),
  });
  const over = (box: Box): boolean =>
    box.right - box.left > 2 && box.bottom - box.top > 2;
  /** The part of an element its scrolling and clipping ancestors leave in view. */
  const seen = (el: Element): Box => {
    let box: Box = el.getBoundingClientRect();
    for (let up = el.parentElement; up; up = up.parentElement)
      if (getComputedStyle(up).overflow !== "visible")
        box = meet(box, up.getBoundingClientRect());
    return box;
  };
  for (const el of root.querySelectorAll("nav [aria-current]"))
    if (el.checkVisibility() && !over(seen(el)))
      found.push({ check: "current row out of view", detail: name(el) });

  const layer = (el: Element): Element => {
    let at: Element = el;
    while (
      at !== root &&
      at.parentElement &&
      !/absolute|fixed|sticky/.test(getComputedStyle(at).position)
    )
      at = at.parentElement;
    return at;
  };

  const controls = [
    ...root.querySelectorAll(
      "a[href], button, input, select, textarea, [role=button], [role=tab], [role=switch], [role=checkbox], [role=combobox], [role=slider]",
    ),
  ]
    .filter((el) =>
      el.checkVisibility({ opacityProperty: true, visibilityProperty: true }),
    )
    .map((el) => ({ el, box: seen(el), layer: layer(el) }))
    .filter(({ box }) => over(box));
  for (const [i, a] of controls.entries()) {
    const right = a.el.getBoundingClientRect().right;
    if (right > window.innerWidth + 1)
      sideways(`${name(a.el)} is cut off at the window's edge`);
    for (const b of controls.slice(i + 1)) {
      if (a.layer !== b.layer || a.el.contains(b.el) || b.el.contains(a.el))
        continue;
      if (over(meet(a.box, b.box)))
        found.push({
          check: "overlap",
          detail: `${name(a.el)} and ${name(b.el)}`,
        });
    }
  }
  return found;
}
