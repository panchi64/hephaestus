import { createSignal, For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  EmptyState,
  errorText,
  InstrumentBand,
  Input,
  PageHeader,
  Panel,
  Resource,
  Row,
  Stack,
  ASSET_IDS,
  StatusFlag,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { dateTime, plural } from "~/lib/format";
import { createInFlight } from "~/lib/inFlight";
import { createDraft } from "~/lib/createDraft";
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
import { SourceRow } from "../components/SourceRow";
import {
  documentCount,
  INDEX_STATUS,
  rebuildingText,
  reindexedText,
  type RagSource,
} from "../model";

export function RagConfigScreen(): JSX.Element {
  const read = useRagSources();
  const sources = createSettled(read);
  const stats = createSettled(useIndexStats());
  const newPath = createDraft(() => "");
  const [rebuilding, setRebuilding] = createSignal(false);
  useUnsavedGuard(newPath.dirty);

  // The reindex call stays open for the whole re-crawl and re-embed, per source.
  const reindexing = createInFlight();
  // Keyed by path, so a second Enter is refused while the first add is open.
  const addingSource = createInFlight();

  // A failed read counts nothing, so no number outlives the list it came from.
  const listed = () => (sources.failed() ? undefined : sources.value());
  const totals = () => (stats.failed() ? undefined : stats.value());
  const all = (): RagSource[] => listed() ?? [];
  const folders = () => all().filter((s) => s.kind === "folder");
  const errorSources = () => all().filter((s) => s.status === "error");
  const degradedSources = () =>
    all().filter((s) => s.status === "stale" || s.status === "error");
  const anyIndexing = () => all().some((s) => s.status === "indexing");

  usePoll(refreshCorpus, 1500, { while: anyIndexing, visibleOnly: true });

  async function startRebuild() {
    if (rebuilding()) return;
    setRebuilding(true);
    try {
      const { rebuilding: started, errors } = await rebuildAllFolders(all());
      if (started > 0) toast.success(rebuildingText(started));
      if (errors.length > 0) {
        toast.error(
          `Couldn't rebuild ${plural(errors.length, "folder")}: ${errorText(errors[0])}`,
        );
      }
    } finally {
      setRebuilding(false);
    }
  }

  async function handleAddSource() {
    const sent = newPath.value();
    const path = sent.trim();
    if (!path) return;
    await addingSource.run(path, async () => {
      try {
        await addRagSource(path);
        newPath.keep("", sent);
        toast.success("Folder added. Indexing has started.", {
          duration: 5000,
        });
      } catch (err) {
        toast.error(`Couldn't add the folder: ${errorText(err)}`);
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
      failure: (err) => `Couldn't remove the folder: ${errorText(err)}`,
    });

  async function handleReindex(source: RagSource) {
    const { id, label } = source;
    await reindexing.run(id, async () => {
      toast.info(`Reindexing ${label}…`);
      try {
        const done = reindexedText(source, await reindexSource(id));
        if (done) toast.success(done);
      } catch (err) {
        toast.error(`Couldn't reindex ${label}: ${errorText(err)}`);
      }
    });
  }

  const sourceRow = (source: Accessor<RagSource>): JSX.Element => (
    <SourceRow
      source={source()}
      reindexing={reindexing.has(source().id)}
      onReindex={(s) => void handleReindex(s)}
      onRemove={(s) => void handleRemove(s)}
    />
  );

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
              disabledReason={listed() ? "Add a folder first" : undefined}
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
            value: listed() ? String(documentCount(all())) : "—",
          },
          {
            label: "Sources",
            value: String(totals()?.totalCollections ?? "—"),
          },
          {
            label: "File chunks",
            value: String(totals()?.totalDocs ?? "—"),
          },
          {
            label: "Search & memory model",
            value: totals() ? (totals()!.embeddingModel ?? "Not set") : "—",
          },
          { label: "Dimensions", value: String(totals()?.dims ?? "—") },
        ]}
      />

      <Resource
        data={read}
        onRetry={refreshCorpus}
        errorMessage="Couldn't load the knowledge base."
      >
        {(rows) => {
          const surfaces = () => rows().filter((s) => s.kind === "surface");
          return (
            <Stack gap={6}>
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
                  <For each={surfaces()} keyed={(s) => s.id}>
                    {sourceRow}
                  </For>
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
                  <For each={folders()} keyed={(s) => s.id}>
                    {sourceRow}
                  </For>
                </Show>
              </Panel>
            </Stack>
          );
        }}
      </Resource>

      <Panel label="Add folder">
        <Stack gap={3}>
          <Row gap={3} align="end">
            <div class="min-w-0 flex-1">
              <Input
                label="Folder path"
                placeholder="/Users/you/Documents"
                value={newPath.value()}
                onInput={(e) => newPath.set(e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && newPath.dirty())
                    void handleAddSource();
                }}
                type="text"
              />
            </div>
            <Button
              variant="primary"
              leading="plus"
              disabled={!newPath.dirty()}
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
                <Row gap={2} align="center" class="flex-wrap">
                  <StatusFlag status={INDEX_STATUS[source.status].flag}>
                    {INDEX_STATUS[source.status].label}
                  </StatusFlag>
                  <Text variant="body" class="min-w-0 break-all font-mono">
                    {source.label}
                  </Text>
                  <Text variant="micro" tone="dim">
                    {source.lastIndexedAt
                      ? `Last indexed ${dateTime(source.lastIndexedAt)}`
                      : "Never indexed"}
                  </Text>
                  <Show when={source.errorHint}>
                    <Text variant="caption" tone="alert">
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
