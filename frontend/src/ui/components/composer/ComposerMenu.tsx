import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../../cx";
import { Text } from "../../primitives/Text";
import { ListGroupHeader } from "../ListGroupHeader";
import { FloatingPanel } from "../Popover";
import { type Rect } from "../popoverPlacement";

export interface ComposerMenuItem {
  /** Unique across the whole menu — it is the row's DOM id, which is what
   *  `aria-activedescendant` on the field points at. */
  id: string;
  /** What picking this inserts, and what the row leads with. */
  label: string;
  /** One line under the label. Optional — a file row is its own description. */
  detail?: string;
  /** Dim trailing note: an argument hint, or which source outranks this name. */
  meta?: string;
}

export interface ComposerMenuGroup {
  id: string;
  /** Heading text. Comes from the backend for the command menu, so a source added
   *  server-side is never a blank section in a client that has not shipped yet. */
  label: string;
  items: ComposerMenuItem[];
}

export interface ComposerMenuProps {
  open: boolean;
  groups: ComposerMenuGroup[];
  /** The field's own rect, re-read each pass. */
  anchor: () => Rect | null;
  /** Id of the row the keyboard is on. The caller owns it, because the caller owns the
   *  keys: focus never leaves the field, so the arrows arrive there. */
  activeId: string | null;
  onPick: (item: ComposerMenuItem) => void;
  /** Hover moves the selection, so mouse and keyboard share one cursor rather than
   *  lighting two different rows at once. */
  onActivate?: (item: ComposerMenuItem) => void;
  /** Shown when the trigger matched nothing. */
  emptyHint?: string;
  /** The rows are still being fetched: the empty arm reads "Loading…" instead of the
   *  hint, so a first `/` never claims "No matches" for a list that hasn't arrived. */
  loading?: boolean;
}

/** The composer's `/` and `@` menu. Render-only: focus stays in the textarea and the panel
 *  is portalled away from it, so the field handles the keys and passes `activeId`. */
export function ComposerMenu(props: ComposerMenuProps): JSX.Element {
  const empty = () => props.groups.every((group) => group.items.length === 0);
  return (
    <FloatingPanel
      open={() => props.open}
      // Dismissal belongs to the field: the menu closes when the typed token does.
      onClose={() => {}}
      passive
      block
      // Holds the field's width; otherwise long rows size the panel wider than the window.
      fit
      // The composer is at the window's foot, where opening below would cover its readout line.
      prefer="above"
      anchor={props.anchor}
      // Square and ruled: it hangs off the composer, which is.
      variant="console"
      panelClass="max-h-72 overflow-y-auto scrollbar-thin py-1"
      panel={() => (
        // The id the field's `aria-controls` points at. Fixed rather than generated:
        // only one composer menu is ever open, because only one field has focus.
        <div id="composer-menu" role="listbox">
          <Show
            when={!empty()}
            fallback={
              <div class="px-3 py-2">
                <Text variant="caption" tone="dim">
                  {props.loading
                    ? "Loading…"
                    : (props.emptyHint ?? "No matches")}
                </Text>
              </div>
            }
          >
            <For each={props.groups.filter((group) => group.items.length > 0)}>
              {(group) => (
                <div>
                  <ListGroupHeader label={group.label} />
                  <For each={group.items}>
                    {(item) => (
                      <div
                        id={item.id}
                        role="option"
                        aria-selected={
                          item.id === props.activeId ? "true" : "false"
                        }
                        // Not `onClick`: the textarea's blur would dismiss the menu before
                        // the click fired.
                        onMouseDown={(e) => {
                          e.preventDefault();
                          props.onPick(item);
                        }}
                        onMouseEnter={() => props.onActivate?.(item)}
                        class={cx(
                          "flex cursor-pointer items-baseline gap-2 px-3 py-1.5",
                          item.id === props.activeId && "bg-raised",
                        )}
                      >
                        <Text
                          variant="label"
                          tone={
                            item.id === props.activeId ? "bright" : "default"
                          }
                          class="shrink-0"
                        >
                          {item.label}
                        </Text>
                        <Show when={item.detail}>
                          <Text
                            variant="meta"
                            tone="dim"
                            class="min-w-0 truncate"
                          >
                            {item.detail}
                          </Text>
                        </Show>
                        <Show when={item.meta}>
                          <Text
                            variant="micro"
                            tone="dim"
                            class="ml-auto shrink-0"
                          >
                            {item.meta}
                          </Text>
                        </Show>
                      </div>
                    )}
                  </For>
                </div>
              )}
            </For>
          </Show>
        </div>
      )}
    />
  );
}
