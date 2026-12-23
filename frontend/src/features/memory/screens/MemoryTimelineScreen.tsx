import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  DirectoryScreen,
  errorText,
  InstrumentBand,
  Icon,
  ListRow,
  Menu,
  Row,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { relativeTime } from "~/lib/format";
import {
  deleteMemory,
  refreshMemories,
  updateMemory,
  useMemories,
} from "../data";
import { DuplicatesDialog } from "../components/DuplicatesDialog";
import { MemoryFormDialog } from "../components/MemoryFormDialog";
import { RecallDialog } from "../components/RecallDialog";
import type { Memory } from "../model";

export function MemoryTimelineScreen(): JSX.Element {
  const memories = useMemories();

  /** The add or edit form; `memory` is null when adding. */
  const [form, setForm] = createSignal<{ memory: Memory | null } | null>(null);
  const [recallOpen, setRecallOpen] = createSignal(false);
  const [dedupOpen, setDedupOpen] = createSignal(false);
  const openAdd = () => setForm({ memory: null });

  const handlePin = async (m: Memory) => {
    try {
      await updateMemory(m.id, { pinned: !m.pinned });
    } catch (err) {
      toast.error(`Couldn't update the memory: ${errorText(err)}`);
    }
  };

  const dialogs = (
    <>
      <Show when={form()}>
        {(open) => (
          <MemoryFormDialog
            memory={open().memory}
            onClose={() => setForm(null)}
          />
        )}
      </Show>
      <Show when={recallOpen()}>
        <RecallDialog onClose={() => setRecallOpen(false)} />
      </Show>
      <Show when={dedupOpen()}>
        <DuplicatesDialog onClose={() => setDedupOpen(false)} />
      </Show>
    </>
  );

  return (
    <DirectoryScreen
      header={
        <SettingsPageHeader
          section="memory"
          actions={
            <Row gap={2} class="flex-wrap">
              <Button
                variant="default"
                leading="search"
                onClick={() => setRecallOpen(true)}
              >
                Recall
              </Button>
              <Button
                variant="default"
                leading="copy"
                onClick={() => setDedupOpen(true)}
              >
                Find duplicates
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
        action: (
          <Button leading="plus" onClick={openAdd}>
            Add memory
          </Button>
        ),
      }}
      noMatch={{ hint: "No memories match your filter." }}
      remove={{
        confirm: (m) => ({
          title: "Delete memory?",
          detail: `"${m.content.length > 80 ? m.content.slice(0, 80) + "…" : m.content}" can't be recovered.`,
          confirmLabel: "Delete",
          tone: "alert",
        }),
        run: (m) => deleteMemory(m.id),
        success: () => "Memory deleted",
        failure: (err) => `Couldn't delete the memory: ${errorText(err)}`,
      }}
      dialogs={dialogs}
    >
      {(mem, actions) => (
        <ListRow
          label={mem.description}
          content
          description={mem.content}
          leading={mem.pinned ? "lock" : "dot"}
          right={
            <span class="flex shrink-0 items-center gap-3">
              <Show when={mem.hasEmbedding}>
                <StatusFlag status="info">Embedded</StatusFlag>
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
                    onSelect: () => setForm({ memory: mem }),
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
