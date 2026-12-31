import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../../cx";
import type { IconName } from "../../icons/registry";
import { Icon } from "../../primitives/Icon";
import { Text } from "../../primitives/Text";
import { ListGroupHeader } from "../ListGroupHeader";
import { FloatingPanel } from "../Popover";
import { type Rect } from "../popoverPlacement";

export interface ComposerMenuItem {
  /** The row's DOM id, which the field's `aria-activedescendant` points at: unique across
   *  the whole menu. */
  id: string;
  /** What kind of thing the row is. */
  icon?: IconName;
  /** What picking this inserts, and what the row leads with. */
  label: string;
  /** What it is or does, in a sentence. */
  detail?: string;
  /** Dim trailing note, always shown. */
  meta?: string;
  /** What to type after it; shown on the highlighted row only. */
  hint?: string;
}

export interface ComposerMenuGroup {
  id: string;
  /** Heading text. The backend's for the command menu, so a new source is never blank. */
  label: string;
  items: ComposerMenuItem[];
}

export interface ComposerMenuProps {
  open: boolean;
  groups: ComposerMenuGroup[];
  /** The field's own rect, re-read each pass. */
  anchor: () => Rect | null;
  /** Id of the highlighted row. The caller's, because focus and the arrows stay in its field. */
  activeId: string | null;
  onPick: (item: ComposerMenuItem) => void;
  /** Hover moves the selection, so mouse and keyboard share one cursor. */
  onActivate?: (item: ComposerMenuItem) => void;
  /** Shown when the trigger matched nothing. */
  emptyHint?: string;
  /** The rows are still being fetched, so an empty menu reads "Loading…". */
  loading?: boolean;
}

/** The widest the name column gets, in characters; longer names are cut. */
const NAME_LIMIT = 24;

/** The composer's `/` and `@` menu. Render-only: focus stays in the textarea and the panel
 *  is portalled away from it, so the field handles the keys and passes `activeId`. */
export function ComposerMenu(props: ComposerMenuProps): JSX.Element {
  const groups = createMemo(() =>
    props.groups.filter((group) => group.items.length > 0),
  );
  const nameWidth = createMemo(() =>
    Math.min(
      NAME_LIMIT,
      Math.max(
        0,
        ...groups().flatMap(({ items }) =>
          items.map(({ label }) => label.length),
        ),
      ),
    ),
  );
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
      panelClass="max-h-72 overflow-y-auto scrollbar-thin py-1"
      panel={() => (
        // The id the field's `aria-controls` points at. Fixed: only one menu is ever open.
        <div id="composer-menu" role="listbox">
          <Show
            when={groups().length > 0}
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
            <For each={groups()}>
              {(group) => (
                <div>
                  <ListGroupHeader label={group.label} />
                  <For each={group.items}>
                    {(item) => {
                      const active = () => item.id === props.activeId;
                      return (
                        <div
                          id={item.id}
                          role="option"
                          aria-selected={active() ? "true" : "false"}
                          // Not `onClick`: the textarea's blur would dismiss the menu before
                          // the click fired.
                          onMouseDown={(e) => {
                            e.preventDefault();
                            props.onPick(item);
                          }}
                          onMouseEnter={() => props.onActivate?.(item)}
                          class={cx(
                            "flex h-7 cursor-pointer items-center gap-2 px-3",
                            active() && "heph-selected-edge bg-raised",
                          )}
                        >
                          <Show when={item.icon}>
                            {(icon) => (
                              <Icon
                                name={icon()}
                                size={14}
                                class={cx(
                                  "shrink-0",
                                  active() ? "text-bright" : "text-mark",
                                )}
                              />
                            )}
                          </Show>
                          <Text
                            variant="label"
                            tone={active() ? "bright" : "default"}
                            class="shrink-0 truncate"
                            style={{ width: `${nameWidth()}ch` }}
                          >
                            {item.label}
                          </Text>
                          <Text
                            variant="caption"
                            tone="dim"
                            class="ml-1 min-w-0 flex-1 truncate"
                          >
                            {item.detail}
                          </Text>
                          <Show when={active() && item.hint}>
                            <Text variant="caption" tone="dim" class="shrink-0">
                              {item.hint}
                            </Text>
                          </Show>
                          <Show when={item.meta}>
                            <Text variant="micro" tone="dim" class="shrink-0">
                              {item.meta}
                            </Text>
                          </Show>
                        </div>
                      );
                    }}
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
