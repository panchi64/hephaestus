import { createMemo, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import {
  highlightCode,
  plainCode,
  splitHighlightedLines,
} from "./codeHighlight";
import { fontStepSize } from "./fontScale";

export interface CodeBlockProps {
  /** The source text to display, verbatim. */
  code: string;
  class?: string;
  /** Forwards the scrolling root, for scroll persistence such as `rememberScroll`.
   *  `DiffView` exposes the same seam, so a caller can swap between the two. */
  ref?: (el: HTMLDivElement) => void;
  /** Optional language for syntax highlighting: a highlight.js name or alias, such
   *  as a file extension ("ts", "py", "yml"). Omitted or unrecognized renders plain,
   *  in the same table/gutter structure. */
  lang?: string;
  /** Zoom step (-2..+2), matching the View panel's font-size control. Default 0. */
  fontStep?: number;
  /** Wraps long lines instead of the default horizontal scroll. Default false. */
  softWrap?: boolean;
}

/** One line of code from `codeHighlight`'s HTML, whose source is already escaped. The one
 *  place that HTML reaches the page. */
export function CodeLine(props: { html: string; class?: string }): JSX.Element {
  return <div class={props.class} innerHTML={props.html || " "} />;
}

/** A monospace code view with a dim, tabular line-number gutter, syntax-highlighted
 *  when `lang` is set and recognized; otherwise a faithful, scrollable plain
 *  rendering that fills its container. */
export function CodeBlock(props: CodeBlockProps): JSX.Element {
  // A trailing newline shouldn't add a phantom blank line.
  const text = createMemo(() => props.code.replace(/\n$/, ""));
  const lines = createMemo(() => text().split("\n"));

  const highlightedLines = createMemo(() => {
    const html = props.lang ? highlightCode(text(), props.lang) : null;
    return html === null ? null : splitHighlightedLines(html);
  });

  const size = createMemo(() => fontStepSize(props.fontStep));
  const cellWrap = (): string =>
    props.softWrap ? "whitespace-pre-wrap break-words" : "whitespace-pre";

  return (
    <div
      ref={(el) => props.ref?.(el)}
      class={cx(
        "scrollbar-thin h-full overflow-auto bg-surface font-mono text-body [font-variant-ligatures:none]",
        props.class,
      )}
      style={{ "font-size": `${size()}px` }}
    >
      <table class="w-full border-collapse">
        <tbody>
          <For each={lines()}>
            {(line, i) => (
              <tr>
                <td class="select-none whitespace-nowrap px-3 py-0 text-right align-top text-dim tabular-nums">
                  {i() + 1}
                </td>
                <td class="w-full py-0 pr-3 align-top text-text">
                  <CodeLine
                    html={highlightedLines()?.[i()] || plainCode(line)}
                    class={cellWrap()}
                  />
                </td>
              </tr>
            )}
          </For>
        </tbody>
      </table>
    </div>
  );
}
