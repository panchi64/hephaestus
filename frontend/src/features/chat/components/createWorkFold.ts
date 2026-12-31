/** Folding the oldest of a running turn's work into bars, by the room beside its message. */

import {
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  type Accessor,
} from "solid-js";
import type { TrailEntry } from "../blocks";
import {
  foldedCount,
  OVERHANG_PX,
  workUnits,
  type WorkUnit,
} from "../workFold";
import { LANE_PX, MARGIN_GAP_PX, STACK_PX } from "../workPlacement";
import { workTicks, type Progress, type WorkTick } from "../workShape";
import { playFold } from "./foldMotion";

/** The lane's header, which its rows start under: `h-6` in `WorkLane`. */
const HEADER_PX = 24;

/** A lane up for less than this is a thread being opened, whose folds are not news. */
const OPENING_MS = 400;

interface WorkFoldDeps {
  trail: Accessor<TrailEntry[]>;
  /** Every step of the turn. */
  ticks: Accessor<WorkTick[]>;
  progress: Accessor<Progress>;
  /** The margin has room for the lane. */
  roomy: Accessor<boolean>;
  /** The lane is drawn. */
  shown: Accessor<boolean>;
  /** The operator has every row written out. */
  open: Accessor<boolean>;
}

export interface WorkFold {
  /** What the lane writes out. */
  written: Accessor<WorkUnit[]>;
  /** The steps drawn as bars. */
  stack: Accessor<WorkTick[]>;
  /** `ref` for what holds the lane, the stack and the message. */
  hostRef: (el: HTMLElement) => void;
  /** `ref` for the message, not stretched to the lane's height. */
  messageRef: (el: HTMLElement) => void;
  /** `ref` for the lane's rows. */
  rowsRef: (el: HTMLElement) => void;
  /** `ref` for one unit of them. */
  unitRef: (id: string, el: HTMLElement) => void;
}

export function createWorkFold(deps: WorkFoldDeps): WorkFold {
  const [message, setMessage] = createSignal({ width: 0, height: Infinity });
  const [heights, setHeights] = createSignal<ReadonlyMap<string, number>>(
    new Map(),
  );
  const unitOf = new WeakMap<Element, string>();
  const elements = new Map<string, HTMLElement>();
  let host: HTMLElement | undefined;
  let messageEl: HTMLElement | undefined;
  let rows: HTMLElement | undefined;

  let frame = 0;
  let sizedMessage: { width: number; height: number } | undefined;
  let sizedUnits = new Map<string, number>();
  const apply = (): void => {
    frame = 0;
    const [size, units] = [sizedMessage, sizedUnits];
    sizedMessage = undefined;
    sizedUnits = new Map();
    if (size) setMessage(size);
    if (units.size > 0) setHeights((known) => new Map([...known, ...units]));
  };
  const measure = (entries: ResizeObserverEntry[]): void => {
    for (const { target, borderBoxSize } of entries) {
      const { inlineSize: width, blockSize: height } = borderBoxSize[0];
      const id = unitOf.get(target);
      if (target === messageEl) sizedMessage = { width, height };
      // A row taken out is reported once more, with no height.
      else if (id !== undefined && target.isConnected)
        sizedUnits.set(id, height);
    }
    // On the next frame: a fold resizes what other observers have reported in this one, which
    // is a window error ("ResizeObserver loop…").
    frame ||= requestAnimationFrame(apply);
  };
  // Made by the first `ref`, which a server render never calls: it has no `ResizeObserver`.
  let observer: ResizeObserver | undefined;
  const watch = (el: HTMLElement): void => {
    observer ??= new ResizeObserver(measure);
    observer.observe(el);
  };

  const units = createMemo(() => workUnits(deps.trail(), deps.progress()));
  /** The newest folded unit. By id, since the trail grows. */
  const upTo = createMemo<string | undefined>((last) => {
    if (!deps.progress().live || !deps.roomy()) return undefined;
    const known = heights();
    const count = foldedCount(
      units(),
      (id) => known.get(id) ?? 0,
      message().height + OVERHANG_PX - HEADER_PX,
      units().findIndex(({ id }) => id === last) + 1,
    );
    return units()[count - 1]?.id;
  });
  const count = () => units().findIndex(({ id }) => id === upTo()) + 1;
  const written = createMemo(() =>
    deps.open() ? units() : units().slice(count()),
  );
  const stack = createMemo(() => {
    if (!deps.progress().live || !deps.roomy()) return deps.ticks();
    const stretches = units()
      .slice(0, count())
      .flatMap(({ entries }) =>
        entries.flatMap((entry) =>
          entry.kind === "steps" ? [entry.groups] : [],
        ),
      );
    return deps.ticks().slice(0, workTicks(stretches, deps.progress()).length);
  });

  let cut = (): void => {};
  let upSince = Infinity;
  createEffect(
    () => ({
      shown: deps.shown(),
      open: deps.open(),
      roomy: deps.roomy(),
      bars: stack().length,
      width: message().width,
      written: deps.shown() ? written().map(({ id }) => id) : [],
      heights: heights(),
    }),
    (now, before) => {
      if (now.shown && !before?.shown) upSince = performance.now();
      const gone = before?.written.filter((id) => !now.written.includes(id));
      if (!before || !gone?.length) return;
      const out = gone.flatMap((id) => elements.get(id) ?? []);
      const height = gone.reduce(
        (sum, id) => sum + (now.heights.get(id) ?? 0),
        0,
      );
      for (const id of gone) elements.delete(id);
      const byTheTurn =
        now.roomy &&
        !before.open &&
        !now.open &&
        now.width === before.width &&
        now.bars > before.bars &&
        performance.now() - upSince > OPENING_MS;
      if (!host || !byTheTurn || height === 0) return;
      cut();
      const marks = [...host.querySelectorAll<HTMLElement>("[data-tick]")];
      // A tall stack joins its bars, so the new ones are found by their share of it.
      const first = Math.floor((before.bars / now.bars) * marks.length);
      cut = playFold({
        host,
        from: {
          left: -(LANE_PX + MARGIN_GAP_PX),
          top: HEADER_PX,
          width: LANE_PX - STACK_PX,
          height,
        },
        rows: out,
        below: now.shown ? rows : undefined,
        marks: marks.slice(Math.min(first, marks.length - 1)),
      });
    },
  );

  onCleanup(() => {
    if (frame) cancelAnimationFrame(frame);
    observer?.disconnect();
    cut();
  });

  return {
    written,
    stack,
    hostRef: (el) => {
      host = el;
    },
    messageRef: (el) => {
      messageEl = el;
      watch(el);
    },
    rowsRef: (el) => {
      rows = el;
    },
    unitRef: (id, el) => {
      unitOf.set(el, id);
      elements.set(id, el);
      watch(el);
    },
  };
}
