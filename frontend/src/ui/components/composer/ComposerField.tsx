import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../../cx";
import { useAutosize } from "../../primitives/useAutosize";
import { tokenSpans, type ComposerTrigger } from "./composerToken";

// The field grows up to this many lines or this share of the window, whichever is smaller,
// then scrolls.
const MAX_ROWS = 10;
const MAX_VIEWPORT_SHARE = 0.4;

/** One token in the accent layer. A file's name splits at its last `/` so the directory can
 *  sit dim beside a bright basename. */
function Token(props: {
  trigger: ComposerTrigger;
  text: string;
  invoked: boolean;
}): JSX.Element {
  const name = () => props.text.slice(1);
  const cut = () => (props.trigger === "@" ? name().lastIndexOf("/") : -1);
  return (
    <span class="heph-tok" data-invoked={props.invoked ? "" : undefined}>
      <span class="heph-tok-sigil">{props.trigger}</span>
      <span class="heph-tok-name">
        <Show when={cut() >= 0} fallback={name()}>
          <span class="heph-tok-dir">{name().slice(0, cut() + 1)}</span>
          {name().slice(cut() + 1)}
        </Show>
      </span>
    </span>
  );
}

export interface ComposerFieldProps {
  /** What the field shows — a recalled message, else the operator's draft. */
  value: string;
  /** Whether the `/` `@` menu is wired: the field becomes a combobox over an accent layer. */
  tokens: boolean;
  /** The `/name` at the head of the text that sending would invoke. */
  invoked: string | undefined;
  recalling: boolean;
  lg: boolean;
  ariaLabel: string | undefined;
  placeholder: string | undefined;
  disabled: boolean | undefined;
  menuOpen: boolean;
  activeDescendant: string | undefined;
  /** Hands the textarea up so the composer can focus it and place the caret. */
  fieldRef: (el: HTMLTextAreaElement) => void;
  onInput: (value: string) => void;
  onKeyDown: (e: KeyboardEvent) => void;
  /** Caret moved or the text changed — the menu follows the token under it. */
  onCaret: () => void;
  onBlur: () => void;
  onPaste: ((e: ClipboardEvent) => void) | undefined;
}

/** The textarea and, when `tokens` is on, the accent layer behind it. The layer paints the
 *  words and the field owns the caret, so the two must occupy the same box. */
export function ComposerField(props: ComposerFieldProps): JSX.Element {
  let field: HTMLTextAreaElement | undefined;
  // Held so its scroll can follow the field's.
  let highlightRef: HTMLDivElement | undefined;

  useAutosize(
    () => field,
    () => props.value,
    { maxRows: MAX_ROWS, maxViewportShare: MAX_VIEWPORT_SHARE },
  );

  // No chrome: the card around the field is the control (§7).
  const fieldClass = () =>
    cx(
      // `text-prose`, the size the sent message is read at. `block`, because an inline-block
      // textarea leaves ~5px under it, which would make the layer taller than the field.
      "block w-full resize-none border-0 bg-transparent text-prose font-sans text-bright placeholder:text-dim outline-none disabled:opacity-40",
      props.lg ? "px-4 py-3" : "px-3 py-2.5",
    );

  /** The field's text split into plain runs and tokens, for the layer behind it. The layer
   *  shares `fieldClass()`: any difference in metrics drifts the colours off the words. */
  const highlighted = () => {
    const shown = props.value;
    // None on a recalled message, whose tokens aren't resolved.
    const spans = props.tokens && !props.recalling ? tokenSpans(shown) : [];
    const runs: {
      text: string;
      trigger: ComposerTrigger | null;
      invoked: boolean;
    }[] = [];
    const plain = (from: number, to: number): void => {
      if (to > from)
        runs.push({
          text: shown.slice(from, to),
          trigger: null,
          invoked: false,
        });
    };
    let at = 0;
    for (const span of spans) {
      plain(at, span.start);
      const text = shown.slice(span.start, span.end);
      runs.push({
        text,
        trigger: span.trigger,
        // Only at the head of the message: the same name on a later line is just text.
        invoked: text === props.invoked && !shown.slice(0, span.start).trim(),
      });
      at = span.end;
    }
    plain(at, shown.length);
    return runs;
  };

  return (
    <div class="relative min-w-0">
      <Show when={props.tokens}>
        <div
          aria-hidden="true"
          ref={(el) => {
            highlightRef = el;
          }}
          class={cx(
            fieldClass(),
            // Inert: the field takes every click, caret move and selection.
            "pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words text-bright",
          )}
        >
          <For each={highlighted()}>
            {(run) => (
              <Show when={run.trigger} fallback={run.text}>
                {(trigger) => (
                  <Token
                    trigger={trigger()}
                    text={run.text}
                    invoked={run.invoked}
                  />
                )}
              </Show>
            )}
          </For>
          {/* A textarea shows a trailing newline; a div collapses it. */}
          {props.value.endsWith("\n") ? " " : ""}
        </div>
      </Show>
      <textarea
        ref={(el) => {
          field = el;
          props.fieldRef(el);
        }}
        value={props.value}
        onInput={(e) => props.onInput(e.currentTarget.value)}
        onKeyDown={(e) => props.onKeyDown(e)}
        // Arrow keys and clicks can move the caret back into a half-typed `/rev`.
        onKeyUp={() => props.onCaret()}
        onClick={() => props.onCaret()}
        // Dismisses the menu, whose `FloatingPanel` is `passive` and has no backdrop.
        onBlur={() => props.onBlur()}
        onScroll={(e) => {
          if (highlightRef) highlightRef.scrollTop = e.currentTarget.scrollTop;
        }}
        onPaste={(e) => props.onPaste?.(e)}
        rows={1}
        // Browsers keep a field's text on disk to restore a session unless told not to.
        autocomplete="off"
        // Short enough not to wrap the resting field onto a second row at a docked width.
        placeholder={props.placeholder ?? "Write a message…"}
        aria-label={props.ariaLabel}
        disabled={props.disabled}
        role={props.tokens ? "combobox" : undefined}
        aria-expanded={
          props.tokens ? (props.menuOpen ? "true" : "false") : undefined
        }
        aria-controls={props.tokens ? "composer-menu" : undefined}
        // Focus stays here, so only this tells a screen reader which row the arrows are on.
        aria-activedescendant={props.activeDescendant}
        class={cx(
          fieldClass(),
          // Transparent glyphs over the coloured layer, with the caret still drawn;
          // `relative` stacks the field above it.
          props.tokens &&
            "relative bg-transparent text-transparent caret-bright",
        )}
      />
    </div>
  );
}
