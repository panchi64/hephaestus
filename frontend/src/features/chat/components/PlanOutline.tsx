import { createEffect, createSignal, For, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text, cx } from "~/ui";
import type { PlanSection } from "../planText";

/** The headings `planSections` counts: the direct children of the plan's documents. */
const HEADINGS = ".heph-prose > :is(h1, h2, h3, h4, h5, h6)";

/** How far under the scroller's top a heading still counts as the one being read. */
const REACHED = 32;

const headingsIn = (scroller: HTMLElement): HTMLElement[] => [
  ...scroller.querySelectorAll<HTMLElement>(HEADINGS),
];

/** The place of the last heading scrolled past, or 0 at the top, and a way to go to one. */
function createPlace(scroller: Accessor<HTMLElement | undefined>): {
  place: Accessor<number>;
  goTo: (index: number) => void;
} {
  const [place, setPlace] = createSignal(0);
  /** Where going to a heading left the scroller. Near the end a short section can't reach
   *  the top, so it stays the one marked until the operator scrolls away from there. */
  let arrivedAt: number | undefined;
  createEffect(
    () => scroller(),
    (el) => {
      if (!el) return;
      const read = (): void => {
        if (el.scrollTop === arrivedAt) return;
        arrivedAt = undefined;
        const top = el.getBoundingClientRect().top + REACHED;
        // At the very end, a last section too short to reach the top is still the one read.
        const ended =
          el.scrollTop > 0 &&
          el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
        const headings = headingsIn(el);
        setPlace(
          ended
            ? headings.length - 1
            : headings.findLastIndex(
                (heading) => heading.getBoundingClientRect().top <= top,
              ),
        );
      };
      el.addEventListener("scroll", read, { passive: true });
      return () => el.removeEventListener("scroll", read);
    },
  );
  return {
    place,
    goTo: (index) => {
      const el = scroller();
      if (!el) return;
      headingsIn(el)[index]?.scrollIntoView({ block: "start" });
      arrivedAt = el.scrollTop;
      setPlace(index);
    },
  };
}

/** The plan's sections beside it, the one being read marked. */
export function PlanOutline(props: {
  sections: PlanSection[];
  scroller: Accessor<HTMLElement | undefined>;
  class?: string;
}): JSX.Element {
  const { place, goTo } = createPlace(() => props.scroller());
  const current = (): number | undefined =>
    (
      props.sections.findLast(({ index }) => index <= place()) ??
      props.sections[0]
    )?.index;
  return (
    <nav aria-label="Plan sections" class={props.class}>
      <ul class="flex flex-col">
        <For each={props.sections}>
          {(section) => {
            const here = (): boolean => current() === section.index;
            return (
              <li>
                <button
                  type="button"
                  aria-current={here() ? "true" : undefined}
                  onClick={() => goTo(section.index)}
                  class={cx(
                    "w-full px-3 py-1.5 text-left hover:bg-raised",
                    here() && "heph-selected-edge bg-raised",
                  )}
                >
                  <Text
                    variant="body"
                    tone={here() ? "bright" : "dim"}
                    class="break-words"
                  >
                    {section.title}
                  </Text>
                </button>
              </li>
            );
          }}
        </For>
      </ul>
    </nav>
  );
}
