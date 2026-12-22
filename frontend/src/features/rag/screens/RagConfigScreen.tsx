import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  ErrorState,
  InstrumentBand,
  Input,
  ListRow,
  Icon,
  LoadingText,
  Menu,
  PageHeader,
  Panel,
  Row,
  Stack,
  ASSET_IDS,
  StatusFlag,
  Text,
  Tooltip,
  confirmThen,
  toast,
  type MenuItem,
} from "~/ui";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { openableSection } from "~/features/health/remediation";
import { isApiError } from "~/lib/api";
import { dateTime, plural, relativeTime } from "~/lib/format";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import { usePoll } from "~/lib/usePoll";
import {
  useRagSources,
  useIndexStats,
  refreshCorpus,
  addRagSource,
  removeRagSource,
  reindexSource,
  rebuildAllFolders,
} from "../data";
import {
  documentCount,
  INDEX_STATUS,
  rebuildingText,
  reindexedText,
  type RagSource,
} from "../model";

/** `Couldn't …`, with the backend's reason when it gave one. */
function failureText(what: string, err: unknown): string {
  return isApiError(err) ? `${what}: ${err.detail}` : what;
}

export function RagConfigScreen(): JSX.Element {
  const settings = useSettingsRoute();
  const sources = createSettled(useRagSources());
  const stats = createSettled(useIndexStats());
  const [newPath, setNewPath] = createSignal("");
  const [rebuilding, setRebuilding] = createSignal(false);

  // The reindex call stays open for the whole re-crawl and re-embed, per source.
  const reindexing = createInFlight();
  // Keyed by path, so a second Enter is refused while the first add is open.
  const addingSource = createInFlight();

  const all = (): RagSource[] => sources.value() ?? [];
  const surfaces = () => all().filter((s) => s.kind === "surface");
  const folders = () => all().filter((s) => s.kind === "folder");
  const errorSources = () => all().filter((s) => s.status === "error");
  const degradedSources = () =>
    all().filter((s) => s.status === "stale" || s.status === "error");
  const anyIndexing = () => all().some((s) => s.status === "indexing");

  usePoll(refreshCorpus, 1500, { while: anyIndexing });

  async function startRebuild() {
    if (rebuilding()) return;
    setRebuilding(true);
    try {
      const { rebuilding: started, errors } = await rebuildAllFolders(all());
      if (started > 0) toast.success(rebuildingText(started));
      if (errors.length > 0) {
        const what = `Couldn't rebuild ${plural(errors.length, "folder")}`;
        toast.error(failureText(what, errors[0]));
      }
    } finally {
      setRebuilding(false);
    }
  }

  async function handleAddSource() {
    const path = newPath().trim();
    if (!path) return;
    await addingSource.run(path, async () => {
      try {
        await addRagSource(path);
        setNewPath("");
        toast.success("Folder added. Indexing has started.", {
          duration: 5000,
        });
      } catch (err) {
        toast.error(failureText("Couldn't add the folder", err));
      }
    });
  }

  // Confirmed rather than undoable: adding the path again would lose its project.
  const handleRemove = (source: RagSource) =>
    confirmThen({
      title: "Remove folder?",
      detail: `Talos stops searching "${source.label}" (${plural(source.docCount, "item")}). The files on disk aren't touched.`,
      confirmLabel: "Remove",
      tone: "alert",
      run: () => removeRagSource(source.id),
      success: "Folder removed",
      failure: (err) => failureText("Couldn't remove the folder", err),
    });

  async function handleReindex(source: RagSource) {
    const { id, label } = source;
    await reindexing.run(id, async () => {
      toast.info(`Reindexing ${label}…`);
      try {
        const done = reindexedText(source, await reindexSource(id));
        if (done) toast.success(done);
      } catch (err) {
        toast.error(failureText(`Couldn't reindex ${label}`, err));
      }
    });
  }

  const folderMenuItems = (source: RagSource): MenuItem[] => [
    {
      label: "Reindex",
      icon: "refresh",
      pending: reindexing.has(source.id),
      hint: "Already reindexing. This can take a few minutes.",
      onSelect: () => void handleReindex(source),
    },
    {
      label: "Remove",
      icon: "trash",
      danger: true,
      onSelect: () => void handleRemove(source),
    },
  ];

  /** The row's controls sit beside it, so a clickable row never nests a button. */
  function sourceRow(source: RagSource): JSX.Element {
    const section = source.settingsSection;
    return (
      <div class="flex items-center gap-2 pr-3">
        <ListRow
          class="min-w-0 flex-1"
          label={source.label}
          leading={source.icon}
          href={source.href ?? undefined}
          onClick={
            section ? () => settings.show(openableSection(section)) : undefined
          }
          right={
            <span class="flex items-center gap-3 shrink-0">
              <Text variant="micro" tone="dim">
                {plural(source.docCount, "item")}
              </Text>
              <Text variant="micro" tone="dim">
                {source.lastIndexedAt
                  ? relativeTime(source.lastIndexedAt)
                  : "—"}
              </Text>
              <StatusFlag status={INDEX_STATUS[source.status].flag}>
                {INDEX_STATUS[source.status].label}
              </StatusFlag>
            </span>
          }
        />
        <Show
          when={source.kind === "folder"}
          fallback={
            <Show when={source.reindexable}>
              <Tooltip label="Reindex" side="top">
                <Button
                  variant="ghost"
                  size="sm"
                  leading="refresh"
                  aria-label={`Reindex ${source.label}`}
                  pending={reindexing.has(source.id)}
                  onClick={() => void handleReindex(source)}
                />
              </Tooltip>
            </Show>
          }
        >
          <Menu
            trigger={
              <span class="px-1 text-dim hover:text-bright">
                <Icon name="more" size={14} />
              </span>
            }
            items={folderMenuItems(source)}
          />
        </Show>
      </div>
    );
  }

  return (
    <Stack gap={6}>
      <PageHeader
        title="Knowledge base"
        subtitle="Every source Talos can search."
        assetId={ASSET_IDS.knowledgeBase}
        actions={
          <Row gap={2}>
            <Show when={errorSources().length > 0}>
              <StatusFlag status="alert">{`${errorSources().length} failed`}</StatusFlag>
            </Show>
            <Button
              variant="primary"
              leading="refresh"
              disabled={folders().length === 0}
              onClick={() => void startRebuild()}
              pending={rebuilding()}
            >
              {rebuilding() ? "Rebuilding…" : "Rebuild index"}
            </Button>
          </Row>
        }
      />

      <InstrumentBand
        items={[
          {
            label: "Items",
            value: sources.value() ? String(documentCount(all())) : "—",
          },
          {
            label: "Sources",
            value: String(stats.value()?.totalCollections ?? "—"),
          },
          {
            label: "File chunks",
            value: String(stats.value()?.totalDocs ?? "—"),
          },
          {
            label: "Search & memory model",
            value: stats.value()
              ? (stats.value()!.embeddingModel ?? "Not set")
              : "—",
          },
          { label: "Dimensions", value: String(stats.value()?.dims ?? "—") },
        ]}
      />

      <Show
        when={sources.value()}
        fallback={
          <Show when={sources.failed()} fallback={<LoadingText />}>
            <ErrorState
              message="Couldn't load the knowledge base."
              onRetry={refreshCorpus}
            />
          </Show>
        }
      >
        <Panel label="Built-in sources" flush>
          <Show
            when={surfaces().length > 0}
            fallback={
              <EmptyState
                icon="library"
                message="No built-in sources"
                hint="Uploads, memory and threads are indexed automatically."
              />
            }
          >
            <For each={surfaces()}>{(source) => sourceRow(source)}</For>
          </Show>
        </Panel>

        <Panel label="Folders" flush>
          <Show
            when={folders().length > 0}
            fallback={
              <EmptyState
                icon="archive"
                message="No folders"
                hint="Enter a folder path below and choose Add."
              />
            }
          >
            <For each={folders()}>{(source) => sourceRow(source)}</For>
          </Show>
        </Panel>
      </Show>

      <Panel label="Add folder">
        <Stack gap={3}>
          <Row gap={3} align="end">
            <div class="flex-1">
              <Input
                label="Folder path"
                placeholder="/Users/you/Documents"
                value={newPath()}
                onInput={(e) => setNewPath(e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && newPath().trim())
                    void handleAddSource();
                }}
                type="text"
              />
            </div>
            <Button
              variant="primary"
              leading="plus"
              disabled={!newPath().trim()}
              pending={addingSource.any()}
              onClick={() => void handleAddSource()}
            >
              Add
            </Button>
          </Row>
          <Text variant="caption" tone="dim">
            The Hephaestus server must be able to read the path. Text files in
            it are indexed.
          </Text>
        </Stack>
      </Panel>

      <Show when={degradedSources().length > 0}>
        <Panel label="Needs attention" state="alert">
          <Stack gap={2}>
            <Text variant="body" tone="warn">
              Talos may miss results from these sources.
            </Text>
            <For each={degradedSources()}>
              {(source) => (
                <Row gap={2} align="center">
                  <StatusFlag status={INDEX_STATUS[source.status].flag}>
                    {INDEX_STATUS[source.status].label}
                  </StatusFlag>
                  <Text variant="body" class="font-mono">
                    {source.label}
                  </Text>
                  <Text variant="micro" tone="dim">
                    {source.lastIndexedAt
                      ? `Last indexed ${dateTime(source.lastIndexedAt)}`
                      : "Never indexed"}
                  </Text>
                  <Show when={source.errorHint}>
                    <Text variant="micro" tone="alert">
                      {source.errorHint!}
                    </Text>
                  </Show>
                  <Show when={source.status === "error"}>
                    <Button
                      variant="ghost"
                      leading="refresh"
                      pending={reindexing.has(source.id)}
                      onClick={() => void handleReindex(source)}
                    >
                      Retry
                    </Button>
                    <Show when={source.kind === "folder"}>
                      <Button
                        variant="danger"
                        leading="trash"
                        onClick={() => void handleRemove(source)}
                      >
                        Remove
                      </Button>
                    </Show>
                  </Show>
                </Row>
              )}
            </For>
          </Stack>
        </Panel>
      </Show>
    </Stack>
  );
}
