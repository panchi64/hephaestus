import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  RevisionHistory,
  refreshRevisions,
  revisionsBase,
} from "~/features/revisions";
import { Button, ErrorState, Segmented } from "~/ui";
import {
  LibraryDetail,
  LibraryDetailResource,
  type LibraryFileSource,
} from "~/features/library";
import {
  refreshPluginDetail,
  usePluginDetail,
  usePluginFilesSettled,
} from "../data";
import {
  binaryNote,
  canPublish,
  contributionParts,
  hasPendingDraft,
  isAgentDrafted,
  type Plugin,
  type PluginVersion,
} from "../model";
import {
  deleteWithConfirm,
  discardWithConfirm,
  exportWithToast,
  openWindowsWithToast,
  publishWithConfirm,
  disableWithToast,
} from "../actions";
import { PluginOverview } from "../components/PluginOverview";
import {
  PluginSecrets,
  hasSecretInput,
  type SecretDraft,
} from "../components/PluginSecrets";
import { PluginStateFlags } from "../components/PluginStateFlags";

function metaOf(p: Plugin): string {
  const parts = contributionParts(p);
  if (isAgentDrafted(p)) parts.push("drafted by an agent");
  if (hasPendingDraft(p)) parts.push("review before publishing");
  return parts.join(" · ");
}

/** A plugin's review screen: what it does and what publishing would change, its
 *  files, its history, and the secrets it uses. Read-only — agents write the
 *  files, the operator decides. */
export function PluginDetailScreen(props: {
  id: string;
  onBack: () => void;
}): JSX.Element {
  const resource = usePluginDetail(() => props.id);

  return (
    <LibraryDetailResource
      data={resource}
      noun="plugin"
      nouns="plugins"
      icon="plug"
      onBack={props.onBack}
      onRetry={refreshPluginDetail}
    >
      {(p) => <PluginDetail plugin={p()} onBack={props.onBack} />}
    </LibraryDetailResource>
  );
}

function PluginDetail(props: {
  plugin: Plugin;
  onBack: () => void;
}): JSX.Element {
  const p = (): Plugin => props.plugin;
  const [picked, setPicked] = createSignal<"draft" | "active" | null>(null);
  const shown = (): PluginVersion => {
    const want = picked();
    if (want === "active" && p().active) return "active";
    if (want === "draft" && p().draft) return "draft";
    return p().draft ? "draft" : "active";
  };
  const files = usePluginFilesSettled(() => p().id, shown);
  const [secretDraft, setSecretDraft] = createSignal<SecretDraft | null>(null);

  const fileSources = (): LibraryFileSource[] =>
    (files.value() ?? []).map((f) => ({
      path: f.path,
      load: () => Promise.resolve(f.content ?? binaryNote(f)),
    }));

  function changed(): void {
    refreshRevisions();
    refreshPluginDetail();
  }

  async function publish(target: Plugin): Promise<void> {
    if (await publishWithConfirm(target)) changed();
  }

  async function disable(target: Plugin): Promise<void> {
    if (await disableWithToast(target)) changed();
  }

  async function discard(target: Plugin): Promise<void> {
    if (await discardWithConfirm(target)) props.onBack();
    else changed();
  }

  async function remove(target: Plugin): Promise<void> {
    if (await deleteWithConfirm(target)) props.onBack();
  }

  return (
    <LibraryDetail
      backLabel="Plugins"
      onBack={props.onBack}
      icon="plug"
      name={p().name}
      meta={metaOf(p())}
      flags={<PluginStateFlags plugin={p()} />}
      published={p().published}
      unsaved={hasSecretInput(secretDraft())}
      onExport={() => void exportWithToast(p())}
      canEdit={false}
      actions={
        <>
          <Show when={p().published && p().active?.windows.length}>
            <Button
              variant="default"
              size="sm"
              leading="grid"
              onClick={() => void openWindowsWithToast(p())}
            >
              Open
            </Button>
          </Show>
          <Show when={canPublish(p())}>
            <Button
              variant="primary"
              size="sm"
              leading="check"
              onClick={() => void publish(p())}
            >
              {p().draft ? "Publish" : "Enable"}
            </Button>
          </Show>
        </>
      }
      menuItems={[
        ...(p().published
          ? [
              {
                label: "Disable",
                icon: "pause" as const,
                onSelect: () => void disable(p()),
              },
            ]
          : []),
        ...(hasPendingDraft(p())
          ? [
              {
                label: "Discard draft",
                icon: "close" as const,
                onSelect: () => void discard(p()),
              },
            ]
          : []),
        {
          label: "Delete",
          icon: "trash" as const,
          danger: true,
          onSelect: () => void remove(p()),
        },
      ]}
      overview={<PluginOverview plugin={p()} />}
      files={fileSources()}
      contentsHeader={
        <>
          <Show when={files.failed()}>
            <ErrorState
              message="Couldn't load the files"
              onRetry={refreshPluginDetail}
            />
          </Show>
          <Show when={p().draft && p().active}>
            <Segmented
              aria-label="Version shown"
              fill={false}
              value={shown() === "active" ? "active" : "draft"}
              onChange={setPicked}
              options={[
                { value: "draft", label: "Draft" },
                { value: "active", label: "Published" },
              ]}
            />
          </Show>
        </>
      }
      history={() => (
        <RevisionHistory
          base={revisionsBase("plugins", p().id)}
          onRestored={changed}
        />
      )}
      extraTabs={[
        {
          value: "secrets",
          label: `Secrets · ${Object.keys((p().draft ?? p().active)?.secrets ?? {}).length}`,
          content: (
            <PluginSecrets
              plugin={p()}
              draft={secretDraft()}
              onDraft={setSecretDraft}
            />
          ),
        },
      ]}
    />
  );
}
