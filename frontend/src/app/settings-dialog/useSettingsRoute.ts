import type { Accessor } from "solid-js";
import { useSearchParam } from "~/lib/useSearchParam";
import { sectionById, type SectionId, type SettingsSection } from "./sections";

/** The query key the dialog's state rides on. */
export const SETTINGS_PARAM = "settings";

/** The param's value when no section was asked for. */
const SETTINGS_LIST = "all";

export interface SettingsRoute {
  /** True while the dialog should be mounted. */
  open: Accessor<boolean>;
  /** The section on screen. Falls back to the first when the param names none,
   *  so a hand-typed slug opens the dialog rather than an empty pane. */
  section: Accessor<SettingsSection>;
  /** No section was asked for, so a narrow dialog shows the section list. */
  listing: Accessor<boolean>;
  /** Open the dialog, optionally on a named section. */
  show: (id?: SectionId) => void;
  select: (id: SectionId) => void;
  /** Back to the section list. */
  list: () => void;
  close: () => void;
}

/**
 * The settings dialog's open state and current section, held in the URL.
 *
 * The param's presence is the open state. Opening pushes, so Back closes the dialog;
 * switching section replaces, so Back doesn't walk through the panes.
 */
export function useSettingsRoute(): SettingsRoute {
  const [raw, setParams] = useSearchParam(SETTINGS_PARAM);
  const select = (id: string): void =>
    setParams({ [SETTINGS_PARAM]: id }, { replace: true, scroll: false });

  return {
    open: () => raw() !== undefined,
    section: () => sectionById(raw()),
    listing: () => raw() === SETTINGS_LIST,
    show: (id) =>
      setParams({ [SETTINGS_PARAM]: id ?? SETTINGS_LIST }, { scroll: false }),
    select,
    list: () => select(SETTINGS_LIST),
    // `undefined` removes the key rather than leaving `?settings=` behind.
    close: () => setParams({ [SETTINGS_PARAM]: undefined }, { scroll: false }),
  };
}
