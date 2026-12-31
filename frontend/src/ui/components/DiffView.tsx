import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { plural } from "~/lib/format";
import { cx } from "../cx";
import { Icon } from "../primitives/Icon";
import { Text } from "../primitives/Text";
import { Button } from "./Button";
import { CodeLine } from "./CodeBlock";
import { firstLines } from "./diffCut";
import {
  filesAt,
  parseDiff,
  type DiffFile,
  type DiffHunk,
  type DiffLine,
} from "./diffParse";
import {
  hunkRows,
  isRenumbered,
  langOf,
  lineNumbers,
  type DiffRow,
} from "./diffRows";
import { fontStepSize } from "./fontScale";

export interface DiffViewProps {
  /** Unified-diff text, of one file or many. */
  diff: string;
  class?: string;
  /** Only this file's part of the patch, by its old or new path, without its name over it. */
  file?: string;
  /** Takes its full height and leaves scrolling to the list it sits in. Otherwise it fills
   *  its container and scrolls itself. */
  flow?: boolean;
  /** Forwards the root, for scroll persistence such as `rememberScroll`. */
  ref?: (el: HTMLDivElement) => void;
  /** Zoom step (-2..+2), matching the View panel's font-size control. Default 0. */
  fontStep?: number;
  /** Wraps long lines in their column. Default true, unlike `CodeBlock`. */
  softWrap?: boolean;
}

/** The narrowest the view is drawn side by side, in px: `@4xl`, where each half still holds
 *  about fifty characters. */
const SIDE_BY_SIDE = 896;

const TINT: Record<DiffLine["kind"], string> = {
  context: "",
  note: "",
  add: "heph-diff-add",
  del: "heph-diff-del",
};
const SIGN: Record<DiffLine["kind"], string> = {
  context: "",
  note: "",
  add: "+",
  del: "−",
};

const NUMBER = "px-2 text-right text-dim tabular-nums select-none";

/** The sign and the code. A wrapped line hangs under its own code. */
function Code(props: { row: DiffRow; wrap: boolean }): JSX.Element {
  return (
    <>
      <span
        class={cx(
          "text-center select-none",
          props.row.line.kind === "add" ? "text-nominal" : "text-alert",
        )}
      >
        {SIGN[props.row.line.kind]}
      </span>
      <CodeLine
        html={props.row.html}
        class={cx(
          "min-w-0 pr-3 pl-1",
          props.wrap
            ? "whitespace-pre-wrap [overflow-wrap:anywhere]"
            : "whitespace-pre",
        )}
      />
    </>
  );
}

function Note(props: { text: string }): JSX.Element {
  return (
    <Text as="p" variant="caption" tone="dim" class="px-3 py-1">
      {props.text}
    </Text>
  );
}

/** One column of code. Old numbers get a column where the file's lines have shifted and the
 *  view has room for it. */
function UnifiedRow(props: {
  row: DiffRow;
  renumbered: boolean;
  wrap: boolean;
}): JSX.Element {
  const numbers = () => lineNumbers(props.row.line, props.renumbered);
  return (
    <div
      class={cx(
        "grid",
        props.wrap
          ? "grid-cols-[var(--diff-no)_1.25rem_minmax(0,1fr)]"
          : "grid-cols-[var(--diff-no)_1.25rem_max-content]",
        props.renumbered &&
          (props.wrap
            ? "@md:grid-cols-[var(--diff-no)_var(--diff-no)_1.25rem_minmax(0,1fr)]"
            : "@md:grid-cols-[var(--diff-no)_var(--diff-no)_1.25rem_max-content]"),
        TINT[props.row.line.kind],
      )}
    >
      <Show when={props.renumbered}>
        <span class={cx(NUMBER, "hidden @md:block")}>{numbers().old}</span>
      </Show>
      <span class={NUMBER}>{numbers().main}</span>
      <Code row={props.row} wrap={props.wrap} />
    </div>
  );
}

function SplitHalf(props: { row?: DiffRow; side: "old" | "new" }): JSX.Element {
  return (
    <Show
      when={props.row}
      fallback={<div class="min-w-0 bg-sunken" aria-hidden="true" />}
    >
      {(row) => (
        <div
          class={cx(
            "grid min-w-0 grid-cols-[var(--diff-no)_1.25rem_minmax(0,1fr)]",
            TINT[row().line.kind],
          )}
        >
          <span class={NUMBER}>
            {props.side === "old" ? row().line.oldNo : row().line.newNo}
          </span>
          <Code row={row()} wrap />
        </div>
      )}
    </Show>
  );
}

function Hunk(props: {
  hunk: DiffHunk;
  lang: string;
  /** The file's lines have shifted, here or in another hunk. */
  renumbered: boolean;
  split: boolean;
  wrap: boolean;
}): JSX.Element {
  const [shut, setShut] = createSignal(false);
  const drawn = createMemo(() => hunkRows(props.hunk, props.lang));
  const range = (): string => {
    const { from, to } = props.hunk;
    return from === to ? `Line ${from}` : `Lines ${from}–${to}`;
  };
  return (
    <>
      <button
        type="button"
        onClick={() => setShut((was) => !was)}
        aria-expanded={shut() ? "false" : "true"}
        class="sticky left-0 flex min-h-7 w-full min-w-0 items-center gap-2 border-y border-line bg-surface px-3 py-1 text-left first:border-t-0 hover:bg-raised"
      >
        <Icon
          name={shut() ? "chevron-right" : "chevron-down"}
          size={12}
          class="shrink-0 text-dim"
        />
        <Text variant="micro" class="shrink-0">
          {range()}
        </Text>
        <Show when={props.hunk.heading}>
          <Text variant="micro" tone="dim" class="min-w-0 truncate">
            {props.hunk.heading}
          </Text>
        </Show>
      </button>
      <Show when={!shut()}>
        <Show
          when={props.split}
          fallback={
            <For each={drawn().rows}>
              {(row) => (
                <Show
                  when={row.line.kind !== "note"}
                  fallback={<Note text={row.line.text} />}
                >
                  <UnifiedRow
                    row={row}
                    renumbered={props.renumbered}
                    wrap={props.wrap}
                  />
                </Show>
              )}
            </For>
          }
        >
          <For each={drawn().split()}>
            {(row) => (
              <Show
                when={!row.note}
                fallback={<Note text={row.note?.line.text ?? ""} />}
              >
                <div class="grid grid-cols-2 divide-x divide-line">
                  <SplitHalf row={row.left} side="old" />
                  <SplitHalf row={row.right} side="new" />
                </div>
              </Show>
            )}
          </For>
        </Show>
      </Show>
    </>
  );
}

/** A file's name as the patch gives it, with a rename spelled out. */
const nameOf = ({ path, oldPath }: DiffFile): string =>
  path && oldPath && path !== oldPath
    ? `${oldPath} → ${path}`
    : path || oldPath;

/** The last patch read. A list opening every file of one patch hands each view the same text. */
let read: { diff: string; files: DiffFile[] } | undefined;

function filesOf(diff: string): DiffFile[] {
  if (read?.diff !== diff) read = { diff, files: parseDiff(diff) };
  return read.files;
}

/** The widest line number, so every row's columns line up. */
function digitsIn(files: DiffFile[]): number {
  let last = 0;
  for (const { hunks } of files)
    for (const { lines } of hunks)
      for (const { oldNo, newNo } of lines)
        last = Math.max(last, oldNo ?? 0, newNo ?? 0);
  return Math.max(String(last).length, 2);
}

/** A unified diff: numbered, highlighted lines, tinted where they changed, with the changed
 *  words marked inside an edited line. Side by side where it is wide enough. */
export function DiffView(props: DiffViewProps): JSX.Element {
  let gauge: HTMLDivElement | undefined;
  let body: HTMLDivElement | undefined;
  const [width, setWidth] = createSignal(0);
  onSettled(() => {
    if (!gauge) return;
    // The gauge has no height, so changing the layout never resizes what is being watched.
    setWidth(gauge.clientWidth);
    const observer = new ResizeObserver(([entry]) =>
      setWidth(entry.contentRect.width),
    );
    observer.observe(gauge);
    return () => observer.disconnect();
  });

  const files = createMemo(() => {
    const all = filesOf(props.diff);
    return props.file === undefined ? all : filesAt(all, props.file);
  });
  const wrap = (): boolean => props.softWrap ?? true;
  // Unwrapped halves would each need a scroller of their own.
  const split = createMemo(() => wrap() && width() >= SIDE_BY_SIDE);
  const digits = createMemo(() => digitsIn(files()));
  const [whole, setWhole] = createSignal(false);
  const drawn = createMemo(() =>
    whole() ? { files: files(), left: 0 } : firstLines(files()),
  );

  return (
    <div
      ref={(el) => props.ref?.(el)}
      class={cx(
        "scrollbar-thin @container bg-surface font-mono text-body text-text [font-variant-ligatures:none]",
        props.flow ? "overflow-x-auto" : "h-full overflow-auto",
        props.class,
      )}
      style={{
        "font-size": `${fontStepSize(props.fontStep)}px`,
        "line-height": "1.55",
        "--diff-no": `calc(${digits()}ch + 1rem)`,
      }}
    >
      <div ref={(el) => (gauge = el)} class="sticky left-0" />
      <Show
        when={files().length > 0}
        fallback={<Note text="There is no diff for this file." />}
      >
        {/* As wide as its longest line when unwrapped, so a tint reaches the end of it. */}
        <div
          ref={(el) => (body = el)}
          tabindex={-1}
          class={cx(!wrap() && "w-max min-w-full")}
        >
          <For each={drawn().files}>
            {(file) => (
              <div>
                <Show when={props.file === undefined}>
                  <div class="sticky top-0 left-0 z-10 border-b border-line bg-surface px-3 py-1.5">
                    <Text
                      as="div"
                      variant="code"
                      tone="bright"
                      class="break-all"
                    >
                      {nameOf(file)}
                    </Text>
                  </div>
                </Show>
                <For each={file.notes}>{(note) => <Note text={note} />}</For>
                <For each={file.hunks}>
                  {(hunk) => (
                    <Hunk
                      hunk={hunk}
                      lang={langOf(file.path || file.oldPath)}
                      renumbered={isRenumbered(file.hunks)}
                      split={split()}
                      wrap={wrap()}
                    />
                  )}
                </For>
              </div>
            )}
          </For>
          <Show when={drawn().left > 0}>
            <div class="sticky left-0 border-t border-line px-3 py-2">
              <Button
                size="sm"
                onClick={() => {
                  // The button goes, so the diff takes its focus.
                  body?.focus({ preventScroll: true });
                  setWhole(true);
                }}
              >
                {`Show ${plural(drawn().left, "more line")}`}
              </Button>
            </div>
          </Show>
        </div>
      </Show>
    </div>
  );
}
