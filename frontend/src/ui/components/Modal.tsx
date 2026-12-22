import { createUniqueId, Show } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";
import {
  dismissal,
  InDialog,
  useOverlay,
  type DismissProps,
} from "../useOverlay";

export interface ModalProps extends DismissProps {
  open: boolean;
  /** Runs on ⌘/Ctrl+Enter anywhere in the dialog and on Enter in a single-line field.
   *  It fires whether or not the submit button is enabled, so it checks for itself. */
  onSubmit?: () => void;
  title?: string;
  /** Footer actions, right-aligned. */
  footer?: JSX.Element;
  /** Max-width utility class override (default narrow column). */
  class?: string;
  /** Drop the body inset. For content that owns its own edges — a list whose
   *  rows should meet the border, a palette whose field sits flush at the top. */
  padded?: boolean;
  children: JSX.Element;
}

/** Centered dialog over a dim backdrop. Appears instantly (no fade). On opening, focus goes
 *  to the element marked `autofocus`, else to the dialog. */
export function Modal(props: ModalProps): JSX.Element {
  let panel: HTMLDivElement | undefined;
  const titleId = createUniqueId();
  const dismiss = dismissal(props);
  const overlay = useOverlay({
    open: () => props.open,
    dialog: true,
    root: () => panel,
    onDismiss: dismiss,
    onSubmit: () => props.onSubmit,
  });

  return (
    <Show when={props.open}>
      <Portal>
        <div
          class="heph-fade-in fixed inset-0 z-50 flex items-center justify-center bg-bg/70 p-4 backdrop-blur-[2px]"
          {...overlay.backdrop}
        >
          <div
            ref={(el) => {
              panel = el;
            }}
            role="dialog"
            aria-modal="true"
            aria-labelledby={props.title ? titleId : undefined}
            tabindex={-1}
            class={cx(
              "heph-rise flex max-h-[85vh] w-full max-w-md flex-col bg-surface shadow-2 outline-none",
              props.class,
            )}
          >
            <Show when={props.title}>
              <header class="flex items-center justify-between gap-4 px-4 pt-4 pb-1">
                <Text
                  id={titleId}
                  variant="body"
                  tone="bright"
                  class="font-medium"
                >
                  {props.title}
                </Text>
                <Show when={props.dismissible !== false}>
                  <button
                    type="button"
                    onClick={dismiss}
                    aria-label="Close"
                    class="text-dim transition-colors hover:text-bright"
                  >
                    <Icon name="close" size={16} />
                  </button>
                </Show>
              </header>
            </Show>
            <div
              class={cx(
                "scrollbar-thin min-h-0 flex-1 overflow-auto",
                props.padded !== false && "p-4",
              )}
            >
              <InDialog value={true}>{props.children}</InDialog>
            </div>
            <Show when={props.footer}>
              <footer class="flex items-center justify-end gap-2 px-4 pt-1 pb-4">
                {props.footer}
              </footer>
            </Show>
          </div>
        </div>
      </Portal>
    </Show>
  );
}
