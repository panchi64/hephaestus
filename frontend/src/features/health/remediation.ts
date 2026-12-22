import { allSectionIds } from "~/app/settings-dialog/sections";

/** The section to open for a fix: a built-in plugin's section only exists while the plugin
 *  is on, so a fix that names a missing one starts where plugins are switched. */
export function openableSection(id: string): string {
  return allSectionIds().includes(id) ? id : "plugins";
}
