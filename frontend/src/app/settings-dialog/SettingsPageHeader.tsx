import { children, createSignal, Show } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { HeaderReadouts, Text, type HeaderReadout } from "~/ui";
import { sectionHeading, type SectionId } from "./sections";

/** Where the dialog's top strip holds the open section's readouts and actions. */
const [strip, setStrip] = createSignal<HTMLElement>();
export { setStrip as setSectionStrip };

export interface SettingsPageHeaderProps {
  /** Id of the `sections.ts` entry this pane renders. */
  section: SectionId;
  readouts?: HeaderReadout[];
  status?: JSX.Element;
  actions?: JSX.Element;
}

/** A section's header: its description at the top of the pane, and its readouts and
 *  actions in the dialog's strip, beside the title the dialog draws. */
export function SettingsPageHeader(
  props: SettingsPageHeaderProps,
): JSX.Element {
  const status = children(() => props.status);
  const actions = children(() => props.actions);
  return (
    <>
      <Show when={strip()}>
        {(mount) => (
          <Portal mount={mount()}>
            <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
              {status()}
              <HeaderReadouts items={props.readouts ?? []} />
              <Show when={actions()}>
                <div class="ml-auto flex items-center gap-2">{actions()}</div>
              </Show>
            </div>
          </Portal>
        )}
      </Show>
      <Text variant="body" tone="dim">
        {sectionHeading(props.section)?.description}
      </Text>
    </>
  );
}
