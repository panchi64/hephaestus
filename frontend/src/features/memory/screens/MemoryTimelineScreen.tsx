import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  DirectoryScreen,
  Divider,
  EmptyState,
  InstrumentBand,
  Icon,
  ListRow,
  LoadingText,
  Menu,
  Modal,
  Row,
  StatusFlag,
  Stack,
  Text,
  Textarea,
  Input,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { num, relativeTime } from "~/lib/format";
import {
  addMemory,
  auditDuplicates,
  deleteMemory,
  recall,
  refreshMemories,
  updateMemory,
  useMemories,
  useMemoriesSettled,
} from "../data";
import type { DuplicateGroup, Memory, RecallHit } from "../model";

export function MemoryTimelineScreen(): JSX.Element {
  const memories = useMemories();
  const settledMemories = useMemoriesSettled();

  /* ── Add / edit ─────────────────────────────────────────────────────────── */
  const [editing, setEditing] = createSignal<Memory | null>(null);
  const [composeOpen, setComposeOpen] = createSignal(false);
  const [draft, setDraft] = createSignal("");
  const [draftDescription, setDraftDescription] = createSignal("");
  const [draftPinned, setDraftPinned] = createSignal(false);
  const [saving, setSaving] = createSignal(false);

  const openAdd = () => {
    setEditing(null);
    setDraft("");
    setDraftDescription("");
    setDraftPinned(false);
    setComposeOpen(true);
  };
  const openEdit = (m: Memory) => {
    setEditing(m);
    setDraft(m.content);
    setDraftDescription(m.description);
    setDraftPinned(m.pinned);
    setComposeOpen(true);
  };
  const saveDraft = async () => {
    const content = draft().trim();
    if (!content || saving()) return;
    setSaving(true);
    const fields = {
      content,
      description: draftDescription().trim(),
      pinned: draftPinned(),
    };
    try {
      const target = editing();
      if (target) {
        await updateMemory(target.id, fields);
        toast.success("Memory updated");
      } else {
        await addMemory(fields);
        toast.success("Memory added");
      }
      setComposeOpen(false);
    } catch {
      toast.error("Unable to save the memory.");
    } finally {
      setSaving(false);
    }
  };

  const handlePin = async (m: Memory) => {
    try {
      await updateMemory(m.id, { pinned: !m.pinned });
      toast.success(m.pinned ? "Memory unpinned" : "Memory pinned");
    } catch {
      toast.error("Unable to update the memory.");
    }
  };

  /* ── Recall ─────────────────────────────────────────────────────────────── */
  const [recallOpen, setRecallOpen] = createSignal(false);
  const [recallQuery, setRecallQuery] = createSignal("");
  const [recallHits, setRecallHits] = createSignal<RecallHit[] | null>(null);
  const [recalling, setRecalling] = createSignal(false);
  const runRecall = async () => {
    const q = recallQuery().trim();
    if (!q || recalling()) return;
    setRecalling(true);
    try {
      setRecallHits(await recall(q, 8));
    } catch {
      toast.error("Recall failed.");
    } finally {
      setRecalling(false);
    }
  };

  /* ── Dedup audit ────────────────────────────────────────────────────────── */
  const [dedupOpen, setDedupOpen] = createSignal(false);
  const [groups, setGroups] = createSignal<DuplicateGroup[] | null>(null);
  const [auditing, setAuditing] = createSignal(false);
  const openDedup = async () => {
    setDedupOpen(true);
    setAuditing(true);
    try {
      setGroups(await auditDuplicates(settledMemories.value() ?? []));
    } catch {
      toast.error("Audit failed.");
      setGroups([]);
    } finally {
      setAuditing(false);
    }
  };
  const deleteFromGroup = async (m: Memory) => {
    try {
      await deleteMemory(m.id);
      setGroups((gs) =>
        (gs ?? [])
          .map((g) => ({
            ...g,
            memories: g.memories.filter((x) => x.id !== m.id),
          }))
          .filter((g) => g.memories.length > 1),
      );
      toast.success("Memory deleted");
    } catch {
      toast.error("Unable to delete the memory.");
    }
  };

  const dialogs = (
    <>
      {/* Add / edit memory */}
      <Modal
        open={composeOpen()}
        onClose={() => setComposeOpen(false)}
        title={editing() ? "Edit memory" : "Add memory"}
      >
        <Stack gap={3}>
          <Input
            label="Description"
            value={draftDescription()}
            onInput={(e) => setDraftDescription(e.currentTarget.value)}
            placeholder="One line saying what this is, e.g. How to address me"
          />
          <Textarea
            label="Content"
            value={draft()}
            onInput={(e) => setDraft(e.currentTarget.value)}
            placeholder="A fact, preference, or piece of context to remember…"
            rows={5}
          />
          <Checkbox
            label="Pinned: Talos always sees this"
            checked={draftPinned()}
            onChange={setDraftPinned}
          />
          <div class="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setComposeOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!draft().trim() || saving()}
              onClick={saveDraft}
            >
              {saving() ? "Saving…" : "Save"}
            </Button>
          </div>
        </Stack>
      </Modal>

      {/* Recall */}
      <Modal
        open={recallOpen()}
        onClose={() => setRecallOpen(false)}
        title="Recall"
        class="max-w-2xl"
      >
        <Stack gap={4}>
          <Row gap={2} align="end">
            <div class="flex-1">
              <Input
                label="Query"
                value={recallQuery()}
                onInput={(e) => setRecallQuery(e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void runRecall();
                }}
                placeholder="What should Talos recall?"
              />
            </div>
            <Button
              variant="primary"
              disabled={!recallQuery().trim() || recalling()}
              onClick={runRecall}
            >
              {recalling() ? "Recalling…" : "Recall"}
            </Button>
          </Row>
          <Show when={recallHits()}>
            <Show
              when={recallHits()!.length}
              fallback={
                <EmptyState
                  icon="search"
                  message="No hits"
                  hint="Nothing recalled for that query."
                />
              }
            >
              <Stack gap={2}>
                <For each={recallHits()!}>
                  {(hit) => (
                    <div class="border border-line bg-surface p-3">
                      <Row justify="between" align="center">
                        <StatusFlag status="info">
                          {hit.matchedBy.toUpperCase()}
                        </StatusFlag>
                        <Text variant="micro" tone="dim">
                          SCORE {num(hit.score, 3)}
                        </Text>
                      </Row>
                      <Text variant="body" class="mt-2">
                        {hit.content}
                      </Text>
                    </div>
                  )}
                </For>
              </Stack>
            </Show>
          </Show>
        </Stack>
      </Modal>

      {/* Dedup audit */}
      <Modal
        open={dedupOpen()}
        onClose={() => setDedupOpen(false)}
        title="Dedup audit"
        class="max-w-2xl"
        footer={
          <Button variant="ghost" onClick={() => setDedupOpen(false)}>
            Close
          </Button>
        }
      >
        <Show
          when={!auditing()}
          fallback={
            <div class="p-4">
              <LoadingText label="Auditing" />
            </div>
          }
        >
          <Show
            when={(groups() ?? []).length}
            fallback={
              <EmptyState
                icon="check"
                message="No duplicates found"
                hint="All memories appear distinct."
              />
            }
          >
            <Stack gap={4}>
              <Text variant="body" tone="dim">
                {(groups() ?? []).length} near-duplicate cluster(s) detected.
                Delete the redundant members.
              </Text>
              <For each={groups() ?? []}>
                {(group) => (
                  <div class="overflow-hidden border border-line bg-surface">
                    <div class="flex items-center justify-between bg-raised px-4 py-2">
                      <Text variant="label" tone="dim">
                        Similarity
                      </Text>
                      <Text variant="readout" tone="warn">
                        {num(group.similarity * 100, 0)}%
                      </Text>
                    </div>
                    <Stack gap={2} class="p-4">
                      <For each={group.memories}>
                        {(m, i) => (
                          <>
                            <Show when={i() > 0}>
                              <Divider />
                            </Show>
                            <Row justify="between" align="start" gap={3}>
                              <Text variant="body" class="min-w-0 break-words">
                                {m.content}
                              </Text>
                              <Button
                                variant="danger"
                                size="sm"
                                leading="trash"
                                onClick={() => deleteFromGroup(m)}
                              >
                                Delete
                              </Button>
                            </Row>
                          </>
                        )}
                      </For>
                    </Stack>
                  </div>
                )}
              </For>
            </Stack>
          </Show>
        </Show>
      </Modal>
    </>
  );

  return (
    <DirectoryScreen
      header={
        <SettingsPageHeader
          section="memory"
          actions={
            <Row gap={2}>
              <Button
                variant="default"
                leading="search"
                onClick={() => {
                  setRecallHits(null);
                  setRecallQuery("");
                  setRecallOpen(true);
                }}
              >
                Recall
              </Button>
              <Button variant="default" leading="copy" onClick={openDedup}>
                Dedup audit
              </Button>
              <Button variant="primary" leading="plus" onClick={openAdd}>
                Add memory
              </Button>
            </Row>
          }
        />
      }
      items={memories}
      onRetry={refreshMemories}
      band={(items) => (
        <InstrumentBand
          items={[
            { label: "Total", value: String(items().length) },
            {
              label: "Pinned",
              value: String(items().filter((m) => m.pinned).length),
            },
            {
              label: "Embedded",
              value: String(items().filter((m) => m.hasEmbedding).length),
            },
          ]}
        />
      )}
      searchPlaceholder="Filter memories…"
      search={(m) => `${m.description}\n${m.content}`}
      sorts={{
        recent: {
          label: "Newest",
          compare: (a, b) => a.createdAt.localeCompare(b.createdAt),
        },
      }}
      initialSort="recent"
      initialDir="desc"
      empty={{
        icon: "database",
        message: "No memories",
        hint: "Nothing stored yet. Add a memory or let Talos learn one.",
      }}
      noMatch={{ hint: "No memories match your filter." }}
      remove={{
        confirm: (m) => ({
          title: "Delete memory?",
          detail: `"${m.content.length > 80 ? m.content.slice(0, 80) + "…" : m.content}" — this cannot be undone.`,
          confirmLabel: "Delete",
          tone: "alert",
        }),
        run: (m) => deleteMemory(m.id),
        success: () => "Memory deleted",
        failure: () => "Unable to delete the memory.",
      }}
      dialogs={dialogs}
    >
      {(mem, actions) => (
        <ListRow
          label={mem.description}
          description={mem.content}
          leading={mem.pinned ? "lock" : "dot"}
          right={
            <span class="flex shrink-0 items-center gap-3">
              <Show when={mem.hasEmbedding}>
                <StatusFlag status="info">Emb</StatusFlag>
              </Show>
              <Text variant="micro" tone="dim">
                {relativeTime(mem.createdAt)}
              </Text>
              <Menu
                trigger={
                  <span class="px-1 text-dim hover:text-bright">
                    <Icon name="more" size={14} />
                  </span>
                }
                items={[
                  {
                    label: mem.pinned ? "Unpin" : "Pin",
                    icon: "lock",
                    onSelect: () => handlePin(mem),
                  },
                  {
                    label: "Edit",
                    icon: "edit",
                    onSelect: () => openEdit(mem),
                  },
                  {
                    label: "Delete",
                    icon: "trash",
                    danger: true,
                    onSelect: () => actions.remove(mem),
                  },
                ]}
              />
            </span>
          }
        />
      )}
    </DirectoryScreen>
  );
}
