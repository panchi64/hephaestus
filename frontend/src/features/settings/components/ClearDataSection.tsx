import { createSignal, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, confirmThen, errorText, Panel, Stack, toast } from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { clearData } from "../data";
import { clearedMessage, type DataKind } from "../clearData";
import { SettingRow } from "./SettingRow";

interface ClearRow {
  kind: DataKind;
  label: string;
  description: string;
  confirmTitle: string;
  confirmDetail: string;
}

const ROWS: ClearRow[] = [
  {
    kind: "chats",
    label: "Threads",
    description: "Every thread, with its history, recap and images.",
    confirmTitle: "Delete every thread?",
    confirmDetail:
      "Every thread goes, including pinned and project threads, with their images and any unmerged code branches. Threads with a turn still running are left in place.",
  },
  {
    kind: "memories",
    label: "Memories",
    description: "Everything Talos has remembered about you.",
    confirmTitle: "Delete every memory?",
    confirmDetail: "Talos forgets everything it has saved, pinned or not.",
  },
  {
    kind: "notifications",
    label: "Notifications",
    description: "Read and unread.",
    confirmTitle: "Delete every notification?",
    confirmDetail: "Read and unread notifications are both deleted.",
  },
  {
    kind: "uploads",
    label: "Uploads",
    description: "Every file you have uploaded, including thread attachments.",
    confirmTitle: "Delete every upload?",
    confirmDetail:
      "Every uploaded file is deleted and removed from the threads that attached it.",
  },
];

export function ClearDataSection(): JSX.Element {
  const [busy, setBusy] = createSignal<DataKind | null>(null);

  const run = (row: ClearRow): Promise<boolean> =>
    confirmThen({
      title: row.confirmTitle,
      detail: `${row.confirmDetail} This cannot be undone.`,
      confirmLabel: `Delete ${row.label.toLowerCase()}`,
      tone: "alert",
      requireText: "delete",
      run: async () => {
        setBusy(row.kind);
        try {
          toast.success(clearedMessage(row.kind, await clearData(row.kind)));
        } finally {
          setBusy(null);
        }
      },
      failure: (err) =>
        `Couldn't delete ${row.label.toLowerCase()}. ${errorText(err)}`,
    });

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="data" />
      <Panel>
        <Stack gap={3}>
          <For each={ROWS}>
            {(row) => (
              <SettingRow label={row.label} description={row.description}>
                <Button
                  variant="danger"
                  size="sm"
                  disabled={busy() !== null}
                  onClick={() => void run(row)}
                >
                  {busy() === row.kind ? "Deleting…" : "Delete all"}
                </Button>
              </SettingRow>
            )}
          </For>
        </Stack>
      </Panel>
    </Stack>
  );
}
