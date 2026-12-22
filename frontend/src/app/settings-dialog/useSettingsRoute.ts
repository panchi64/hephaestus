import type { Accessor } from "solid-js";
import { useSearchParam } from "~/lib/useSearchParam";
import { sectionById, type SectionId, type SettingsSection } from "./sections";

/** The query key the dialog's state rides on. */
export const SETTINGS_PARAM = "settings";

export interface SettingsRoute {
  /** True while the dialog should be mounted. */
  open: Accessor<boolean>;
  /** The section on screen. Falls back to the first when the param names none,
   *  so a hand-typed slug opens the dialog rather than an empty pane. */
  section: Accessor<SettingsSection>;
  /** Open the dialog, optionally on a named section. */
  show: (id?: SectionId) => void;
  select: (id: SectionId) => void;
  close: () => void;
}

/**
 * The settings dialog's open state and current section, held in the URL.
 *
 * Unlike `useTabParam`, the default section is written too, because the param's presence
 * is the open state. Opening pushes, so Back closes the dialog; switching section replaces,
 * so Back doesn't walk through the panes.
 */
export function useSettingsRoute(): SettingsRoute {
  const [raw, setParams] = useSearchParam(SETTINGS_PARAM);

  return {
    open: () => raw() !== undefined,
    section: () => sectionById(raw()),
    show: (id) =>
      setParams(
        { [SETTINGS_PARAM]: id ?? sectionById(undefined).id },
        { scroll: false },
      ),
    select: (id) =>
      setParams({ [SETTINGS_PARAM]: id }, { replace: true, scroll: false }),
    // `undefined` removes the key rather than leaving `?settings=` behind.
    close: () => setParams({ [SETTINGS_PARAM]: undefined }, { scroll: false }),
  };
}
