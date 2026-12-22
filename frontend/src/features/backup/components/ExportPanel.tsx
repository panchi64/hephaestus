import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  Divider,
  ErrorState,
  InfoHint,
  Input,
  Panel,
  Resource,
  Row,
  SavingFields,
  Stack,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { isApiError } from "~/lib/api";
import { bytes } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import { exportBackup, refreshBackup, useBackupContents } from "../data";
import {
  backupFileName,
  exportNotes,
  groupAmount,
  groupLabel,
  isPartial,
  type Note,
} from "../groups";
import { Notes } from "./Notes";
import type { BackupInclude, BackupManifestItem } from "../model";

interface ReadyFile {
  name: string;
  blob: Blob;
  notes: Note[];
}

function download(file: ReadyFile): void {
  const url = URL.createObjectURL(file.blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function ExportPanel(): JSX.Element {
  const listing = useBackupContents();
  const contents = createSettled(listing);

  /** Holds only the exclusions, so a section the backend adds later is included by
   *  default rather than silently dropped. */
  const [excluded, setExcluded] = createSignal<BackupInclude[]>([]);
  const sections = (): BackupInclude[] => contents.value()?.sections ?? [];
  const includes = (): BackupInclude[] =>
    sections().filter((s) => !excluded().includes(s));
  const held = (section: string): BackupManifestItem | undefined =>
    contents.value()?.items.find((i) => i.name === section);

  const [secret, setSecret] = createSignal("");
  const [exporting, setExporting] = createSignal(false);
  const [error, setError] = createSignal<string | null>(null);
  const [ready, setReady] = createSignal<ReadyFile | null>(null);

  const toggle = (item: BackupInclude): void => {
    setExcluded((s) =>
      s.includes(item) ? s.filter((x) => x !== item) : [...s, item],
    );
  };

  async function runExport(): Promise<void> {
    setError(null);
    setReady(null);
    setExporting(true);
    try {
      const file = await exportBackup(secret(), includes());
      if (!file) return;
      const notes = exportNotes(file);
      setReady({ name: backupFileName(new Date()), blob: file.blob, notes });
      setSecret("");
      if (!isPartial(notes)) toast.success("Backup ready to download.");
    } catch (err) {
      setError(
        isApiError(err) ? err.detail : "The connection to the backend dropped.",
      );
    } finally {
      setExporting(false);
    }
  }

  return (
    <Panel label="Export">
      <Stack gap={4}>
        <Text variant="body" tone="dim">
          One encrypted file, sealed with the recovery passphrase below rather
          than your login password, so it can be restored on another host. A
          large file needs a host with enough memory: the export says how much.
        </Text>
        <Stack gap={2}>
          <Row align="center" justify="between">
            <Text variant="label" tone="dim">
              Include
            </Text>
            <Row gap={1} align="center">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setExcluded([])}
                disabled={excluded().length === 0}
              >
                All
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setExcluded([...sections()])}
                disabled={includes().length === 0}
              >
                None
              </Button>
            </Row>
          </Row>
          <Resource
            data={listing}
            errorMessage="Couldn't read what there is to back up"
            onRetry={refreshBackup}
          >
            {(loaded) => (
              <For each={loaded().sections}>
                {(item) => (
                  <Row gap={2} align="center">
                    <Checkbox
                      label={groupLabel(item)}
                      checked={!excluded().includes(item)}
                      onChange={() => toggle(item)}
                    />
                    <Show when={held(item)}>
                      {(group) => (
                        <Text variant="micro" tone="dim">
                          {groupAmount(group())}
                        </Text>
                      )}
                    </Show>
                  </Row>
                )}
              </For>
            )}
          </Resource>
        </Stack>
        <Text variant="caption" tone="dim">
          Threads and Uploads always include private ones, so exporting either
          asks for your PIN while the Private area is locked. Private ones
          aren't in the numbers above, and they stay private after a restore.
          Anyone with this file and its recovery passphrase can read them
          without the PIN.
        </Text>
        <Show when={contents.value()}>
          {(loaded) => (
            <Text variant="caption" tone="dim">
              {`Not included: ${loaded().notIncluded.join("; ")}.`}
            </Text>
          )}
        </Show>
        <Divider />
        <Row gap={2} align="center">
          <Text variant="label" tone="dim">
            Recovery passphrase
          </Text>
          <InfoHint label="Chosen for each export and stored nowhere. It is the only thing that opens the file: lose it and the backup can't be recovered." />
        </Row>
        <SavingFields saving={exporting()}>
          <Input
            type="password"
            aria-label="Recovery passphrase"
            value={secret()}
            onInput={(e) => {
              setSecret(e.currentTarget.value);
              setError(null);
            }}
            placeholder="••••••••"
          />
        </SavingFields>
        <Show when={error()}>
          {(reason) => (
            <ErrorState
              message="Couldn't export the backup"
              hint={reason()}
              onRetry={() => void runExport()}
            />
          )}
        </Show>
        <Show when={ready()}>
          {(file) => (
            <Stack gap={2}>
              <Row gap={2} align="center" justify="between">
                <Row gap={2} align="center">
                  <StatusFlag
                    status={isPartial(file().notes) ? "warn" : "nominal"}
                    dot
                  >
                    {isPartial(file().notes) ? "Read this first" : "Ready"}
                  </StatusFlag>
                  <Text variant="micro" tone="dim">
                    {`${file().name} · ${bytes(file().blob.size)}`}
                  </Text>
                </Row>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="download"
                  onClick={() => download(file())}
                >
                  Download
                </Button>
              </Row>
              <Notes notes={file().notes} />
            </Stack>
          )}
        </Show>
        <Button
          variant="primary"
          leading="download"
          onClick={() => void runExport()}
          disabled={includes().length === 0 || !secret() || exporting()}
        >
          {exporting() ? "Exporting…" : "Export backup"}
        </Button>
      </Stack>
    </Panel>
  );
}
