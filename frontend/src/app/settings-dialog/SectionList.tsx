import { createEffect, createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Disclosure,
  Input,
  ListRow,
  RailIconButton,
  Text,
  Tooltip,
  cx,
} from "~/ui";
import { readLS, writeLS } from "~/lib/storage";
import {
  settingsGroups,
  type SectionId,
  type SettingsSection,
} from "./sections";
import { searchSettingsSections } from "./sections-search";

/** The collapsed groups: view state, not persisted. */
const [collapsed, setCollapsed] = createSignal<ReadonlySet<string>>(new Set());

const NAV_COLLAPSED_KEY = "heph.settings.navCollapsed";

/** Whether the column is down to its icon rail; unreadable storage reads as expanded. */
const [navCollapsed, setNavCollapsed] = createSignal(
  readLS(NAV_COLLAPSED_KEY) === "1",
);

function toggleNav(): void {
  const next = !navCollapsed();
  setNavCollapsed(next);
  writeLS(NAV_COLLAPSED_KEY, next ? "1" : "0");
}

function NavToggle(): JSX.Element {
  return (
    <RailIconButton
      icon="panel-right"
      flip
      label={
        navCollapsed()
          ? "Expand settings navigation"
          : "Collapse settings navigation"
      }
      aria-expanded={navCollapsed() ? "false" : "true"}
      onClick={toggleNav}
    />
  );
}

function toggleGroup(id: string): void {
  setCollapsed((prev) => {
    const next = new Set(prev);
    if (!next.delete(id)) next.add(id);
    return next;
  });
}

function unfoldGroup(id: string): void {
  setCollapsed((prev) => {
    if (!prev.has(id)) return prev;
    const next = new Set(prev);
    next.delete(id);
    return next;
  });
}

/** The part that scrolls, under a strip that stays in line with the pane's. */
const LIST_CLASS =
  "scrollbar-thin flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-2 py-2";

/** A search field over every section, with the sections grouped under collapsible
 *  headings, or flat and ranked while searching. */
export function SectionList(props: {
  active?: SettingsSection;
  onSelect: (id: SectionId) => void;
  /** The list is the whole dialog: it takes the width and has no icon rail. */
  fill?: boolean;
}): JSX.Element {
  const [query, setQuery] = createSignal("");
  const hits = () => searchSettingsSections(query());
  const searching = () => query().trim() !== "";
  const iconsOnly = () => !props.fill && navCollapsed();

  // Expands the group of a section arrived at. It must not track `collapsed`, or
  // collapsing the group you are in would expand it again.
  const arrival = createMemo(
    () => {
      const id = props.active?.id;
      const group = settingsGroups().find((g) =>
        g.sections.some((s) => s.id === id),
      )?.id;
      return { id, group };
    },
    { equals: (a, b) => a.id === b.id && a.group === b.group },
  );
  let nav: HTMLElement | undefined;
  createEffect(
    () => arrival().group,
    (group) => {
      if (group) unfoldGroup(group);
    },
  );
  createEffect(
    // A plugin's sections join once its switch has been read, and push the rest down.
    () => [arrival(), iconsOnly(), settingsGroups()],
    () => {
      // A frame later the row is drawn, its group open again if it was collapsed.
      const frame = requestAnimationFrame(() =>
        nav?.querySelector("[aria-current]")?.scrollIntoView({
          block: "nearest",
        }),
      );
      return () => cancelAnimationFrame(frame);
    },
  );

  const row = (section: SettingsSection, meta?: string) => (
    <Tooltip
      delay={1000}
      side="right"
      label={section.description}
      class="block w-full"
    >
      <ListRow
        label={section.label}
        leading={section.icon}
        selected={section.id === props.active?.id}
        right={
          meta ? (
            <Text variant="micro" tone="dim">
              {meta}
            </Text>
          ) : undefined
        }
        onClick={() => props.onSelect(section.id)}
      />
    </Tooltip>
  );

  return (
    <nav
      ref={(el) => {
        nav = el;
      }}
      class={cx(
        "flex min-h-0 flex-col border-line",
        !props.fill && "border-r",
        props.fill ? "flex-1" : iconsOnly() ? "w-12 shrink-0" : "w-56 shrink-0",
      )}
      aria-label="Settings sections"
    >
      <Show when={iconsOnly()}>
        <div
          data-strip=""
          class="flex h-strip shrink-0 items-center justify-center border-b border-line-strong"
        >
          <NavToggle />
        </div>
        <div class={cx(LIST_CLASS, "items-center")}>
          <RailIconButton
            icon="search"
            label="Search settings"
            onClick={toggleNav}
          />
          <For each={settingsGroups()}>
            {(group) => (
              <div class="flex flex-col gap-0.5 border-t border-line pt-2">
                <For each={group.sections}>
                  {(section) => (
                    <RailIconButton
                      icon={section.icon}
                      label={section.label}
                      active={section.id === props.active?.id}
                      onClick={() => props.onSelect(section.id)}
                    />
                  )}
                </For>
              </div>
            )}
          </For>
        </div>
      </Show>
      <Show when={!iconsOnly()}>
        <div
          data-strip=""
          class="flex h-strip shrink-0 items-center gap-1 border-b border-line-strong px-2"
        >
          <div class="min-w-0 flex-1">
            <Input
              leading="search"
              placeholder="Search settings…"
              aria-label="Search settings"
              value={query()}
              onInput={(e) => setQuery(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  const first = hits()[0];
                  if (first) props.onSelect(first.section.id);
                  return;
                }
                // Escape clears a typed query before it reaches the dialog.
                if (e.key === "Escape" && searching()) {
                  e.stopPropagation();
                  setQuery("");
                }
              }}
            />
          </div>
          <Show when={!props.fill}>
            <NavToggle />
          </Show>
        </div>

        <div class={LIST_CLASS}>
          <Show
            when={searching()}
            fallback={
              <For each={settingsGroups()}>
                {(group) => (
                  <Disclosure
                    label={group.label}
                    open={!collapsed().has(group.id)}
                    onToggle={() => toggleGroup(group.id)}
                    triggerClass="w-full px-2 py-1"
                    class="mt-0.5 flex flex-col gap-0.5"
                  >
                    <For each={group.sections}>{(section) => row(section)}</For>
                  </Disclosure>
                )}
              </For>
            }
          >
            <Show
              when={hits().length}
              fallback={
                <Text variant="caption" tone="dim" class="px-3 py-2">
                  Nothing matches “{query().trim()}”.
                </Text>
              }
            >
              <div class="flex flex-col gap-0.5">
                <For each={hits()}>
                  {(hit) => row(hit.section, hit.group.label)}
                </For>
              </div>
            </Show>
          </Show>
        </div>
      </Show>
    </nav>
  );
}
