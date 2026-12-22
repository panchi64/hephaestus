import { windowActions } from "~/lib/stores/pluginWindows";
import { failureText } from "~/features/library/model";
import { switchWithToast } from "~/features/library/actions";
import { confirmThen, toast } from "~/ui";
import {
  deletePlugin,
  discardDraft,
  exportPlugin,
  publishPlugin,
  unpublishPlugin,
} from "./data";
import {
  accessSummary,
  hasPendingDraft,
  publishTarget,
  type Plugin,
} from "./model";
import { fetchPluginWindows } from "./windows";

/** Confirms against the hosts and secrets the plugin will use, then publishes
 *  the draft (or re-enables a disabled plugin). Resolves true when it did. */
export async function publishWithConfirm(plugin: Plugin): Promise<boolean> {
  const target = publishTarget(plugin);
  if (!target) return false;
  const [verb, done] = plugin.draft
    ? ["Publish", "published"]
    : ["Enable", "enabled"];
  return confirmThen({
    title: `${verb} "${plugin.name}"?`,
    detail: `Its ${target.tools.length === 1 ? "tool becomes" : "tools become"} callable in the thread's VM. ${accessSummary(target).join(" ")}`,
    confirmLabel: verb,
    run: () => publishPlugin(plugin.id),
    success: `"${plugin.name}" ${done}`,
    failure: (err) =>
      failureText(`Couldn't ${verb.toLowerCase()} "${plugin.name}"`, err),
  });
}

/** Offers Undo only without a pending draft, which publishing again would promote. */
export async function disableWithToast(plugin: Plugin): Promise<boolean> {
  const done = `"${plugin.name}" disabled. Its tools are off.`;
  const undoable = !hasPendingDraft(plugin);
  const disabled = await switchWithToast({
    run: (on) => (on ? publishPlugin(plugin.id) : unpublishPlugin(plugin.id)),
    on: false,
    failure: `Couldn't disable "${plugin.name}"`,
    done: undoable ? done : undefined,
  });
  if (disabled && !undoable) toast.success(done);
  return disabled;
}

/** Resolves true when the plugin no longer exists afterwards. */
export async function discardWithConfirm(plugin: Plugin): Promise<boolean> {
  if (!hasPendingDraft(plugin)) return false;
  let deleted = false;
  const ok = await confirmThen({
    title: `Discard the draft of "${plugin.name}"?`,
    detail: plugin.active
      ? "The draft is deleted. The published version keeps running."
      : "It has never been published, so the plugin is deleted with its draft.",
    confirmLabel: "Discard",
    tone: "alert",
    run: async () => {
      const left = await discardDraft(plugin.id);
      deleted = left === null;
      toast.success(left ? "Draft discarded" : `Deleted "${plugin.name}"`);
    },
    failure: (err) => failureText("Couldn't discard the draft", err),
  });
  return ok && deleted;
}

/** Resolves true when the plugin was deleted. */
export async function deleteWithConfirm(plugin: Plugin): Promise<boolean> {
  return confirmThen({
    title: `Delete "${plugin.name}"?`,
    detail:
      "The plugin, its versions and its stored secrets are permanently removed. Export it first if you want a copy.",
    confirmLabel: "Delete",
    tone: "alert",
    run: () => deletePlugin(plugin.id),
    success: `Deleted "${plugin.name}"`,
    failure: (err) => failureText(`Couldn't delete "${plugin.name}"`, err),
  });
}

/** Opens every window a published plugin offers. */
export async function openWindowsWithToast(plugin: Plugin): Promise<void> {
  try {
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    for (const spec of await fetchPluginWindows())
      if (spec.pluginId === plugin.id) windowActions.open(spec, viewport);
  } catch (err) {
    toast.error(failureText(`Couldn't open "${plugin.name}"`, err));
  }
}

export async function exportWithToast(plugin: Plugin): Promise<void> {
  try {
    await exportPlugin(plugin.id, plugin.name);
  } catch (err) {
    toast.error(failureText(`Couldn't export "${plugin.name}"`, err));
  }
}
