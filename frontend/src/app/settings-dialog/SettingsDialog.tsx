import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useMediaQuery } from "~/lib/useMediaQuery";
import { Button, FramedOverlay, Icon, Panel, Text } from "~/ui";
import { SectionList } from "./SectionList";
import { SettingsPane } from "./SettingsPane";
import { setSectionStrip } from "./SettingsPageHeader";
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
            <header class="flex min-h-strip shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b border-line-strong px-5 py-1">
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
              <Text
                id={TITLE_ID}
                as="h2"
                variant="title"
                tone="bright"
                truncate
              >
                {listOnly() ? "Settings" : route.section().label}
              </Text>
              {/* On a narrow screen a section's actions take a line of their own. */}
              <div
                ref={setSectionStrip}
                class="min-w-0 flex-1 max-md:order-last max-md:basis-full max-md:empty:hidden"
              />
              <button
                type="button"
                onClick={route.close}
                aria-label="Close settings"
                class="ml-auto shrink-0 text-dim hover:text-bright"
              >
                <Icon name="close" size={16} />
              </button>
            </header>

            <Show
              when={listOnly()}
              fallback={
                <div class="scrollbar-thin min-h-0 flex-1 overflow-y-auto p-5">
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
