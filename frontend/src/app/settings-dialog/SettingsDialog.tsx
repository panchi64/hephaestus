import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useMediaQuery } from "~/lib/useMediaQuery";
import { Button, FramedOverlay, Icon, Panel, Text } from "~/ui";
import { SectionList } from "./SectionList";
import { SettingsPane } from "./SettingsPane";
import { groupForSection } from "./sections";
import { useSettingsRoute } from "./useSettingsRoute";

const TITLE_ID = "settings-dialog-title";

/** Below Tailwind's `md`, the section list and the section take turns. */
const ONE_COLUMN = "(max-width: 47.99rem)";

/** Every configuration surface in one overlay, mounted once by the shell and opened by
 *  `?settings=<section>`. */
export function SettingsDialog(): JSX.Element {
  const route = useSettingsRoute();
  const narrow = useMediaQuery(ONE_COLUMN);
  const listOnly = (): boolean => narrow() && route.listing();
  const crumb = (): string => {
    if (listOnly()) return "SETTINGS";
    // Beside the back button there is room for the section's name alone.
    if (narrow()) return route.section().label.toUpperCase();
    const group = groupForSection(route.section().id);
    return ["SETTINGS", group?.label, route.section().label.toUpperCase()]
      .filter(Boolean)
      .join(" · ");
  };

  return (
    <FramedOverlay
      open={route.open()}
      onClose={route.close}
      // Every way out is a navigation, which each section's `useUnsavedGuard` asks about.
      dirty={false}
      labelledBy={TITLE_ID}
      /* A fixed height, so a long section scrolls in the pane instead of resizing the
         frame and redrawing its marks. */
      class="h-[80vh] min-w-0 max-w-4xl"
    >
      {/* `bare`: a card would put a second surface inside the frame's glass. */}
      <Panel bare flush fill class="h-full">
        <div class="flex h-full min-h-0">
          <Show when={!narrow()}>
            <SectionList active={route.section()} onSelect={route.select} />
          </Show>

          <div class="flex min-h-0 min-w-0 flex-1 flex-col">
            <header class="flex items-start justify-between gap-4 px-5 pt-4 pb-1">
              <span class="flex min-w-0 items-center gap-2">
                <Show when={narrow() && !route.listing()}>
                  <Button
                    variant="ghost"
                    size="sm"
                    leading="chevron-left"
                    class="shrink-0"
                    onClick={route.list}
                  >
                    All settings
                  </Button>
                </Show>
                <span id={TITLE_ID} class="min-w-0 truncate">
                  <Text variant="meta" tone="dim">
                    {crumb()}
                  </Text>
                </span>
              </span>
              <button
                type="button"
                onClick={route.close}
                aria-label="Close settings"
                class="shrink-0 text-dim transition-colors hover:text-bright"
              >
                <Icon name="close" size={16} />
              </button>
            </header>

            <Show
              when={listOnly()}
              fallback={
                <div class="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-5 pt-2 pb-5">
                  <SettingsPane section={route.section()} />
                </div>
              }
            >
              <SectionList fill onSelect={route.select} />
            </Show>
          </div>
        </div>
      </Panel>
    </FramedOverlay>
  );
}
