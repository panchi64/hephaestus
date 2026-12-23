import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text, toast } from "~/ui";
import {
  compareByName,
  compareByUpdated,
  LibraryDirectory,
} from "~/features/library";
import { failureText } from "~/features/library/model";
import { createSettled } from "~/lib/settled";
import { importPlugin, refreshPlugins, usePlugins } from "../data";
import { contributionParts, hasPendingDraft } from "../model";
import { deleteWithConfirm, exportWithToast } from "../actions";
import { PluginDraftsSection } from "../components/PluginDraftsSection";
import { PluginStateFlags } from "../components/PluginStateFlags";

export function PluginsDirectoryScreen(props: {
  onOpen: (id: string) => void;
}): JSX.Element {
  const plugins = usePlugins();
  const pluginsRead = createSettled(plugins);
  const [importing, setImporting] = createSignal(false);

  async function handleImport(file: File | undefined): Promise<void> {
    if (!file || importing()) return;
    setImporting(true);
    try {
      const plugin = await importPlugin(file);
      toast.success(`Imported "${plugin.name}" as a draft`, {
        action: {
          label: "Open",
          onClick: () => props.onOpen(plugin.id),
          outlivesLock: true,
        },
      });
    } catch (err) {
      toast.error(failureText("Couldn't import the plugin", err));
    } finally {
      setImporting(false);
    }
  }

  const awaiting = () =>
    (pluginsRead.value() ?? []).filter(hasPendingDraft).length;

  return (
    <LibraryDirectory
      section="plugins"
      noun="plugin"
      nouns="plugins"
      icon="plug"
      items={plugins()}
      onRetry={refreshPlugins}
      sorts={{
        name: { label: "Name", compare: compareByName },
        updated: { label: "Updated", compare: compareByUpdated },
      }}
      initialSort="name"
      initialDir="asc"
      readouts={[{ label: "Awaiting you", value: awaiting() }]}
      importHint="Accepts a plugin zip. It lands as a draft so you can read it before publishing."
      draftHint="Nothing in a draft is used. Publishing is what lets agents use it, so review the hosts, secrets, tools, agents and skills it adds first."
      importAccept=".zip"
      importing={importing()}
      onImport={(file) => void handleImport(file)}
      onOpen={(plugin) => props.onOpen(plugin.id)}
      emptyCreateHint="Plugins appear here when an agent drafts one, or when you import a zip."
      rowRight={(plugin) => (
        <>
          <Text variant="micro" tone="dim">
            {contributionParts(plugin).join(" · ").toUpperCase()}
          </Text>
          <PluginStateFlags plugin={plugin} />
        </>
      )}
      menuItems={(plugin) => [
        {
          label: "Open",
          icon: "eye",
          onSelect: () => props.onOpen(plugin.id),
        },
        {
          label: "Export",
          icon: "download",
          onSelect: () => void exportWithToast(plugin),
        },
        {
          label: "Delete",
          icon: "trash",
          danger: true,
          onSelect: () => void deleteWithConfirm(plugin),
        },
      ]}
    >
      <PluginDraftsSection />
    </LibraryDirectory>
  );
}
