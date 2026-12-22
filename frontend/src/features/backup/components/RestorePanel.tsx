import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirm,
  cx,
  ErrorState,
  HIDDEN_FILE_INPUT,
  Input,
  Panel,
  Row,
  Stack,
  StatusFlag,
  Text,
  toast,
  useFileDrop,
} from "~/ui";
import { isApiError } from "~/lib/api";
import { bytes } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import { importBackup, useBackupContents } from "../data";
import { groupLabel, summarize } from "../groups";
import type { BackupImportReport } from "../model";

const anyOf = (counts: Record<string, number>): boolean =>
  Object.values(counts).some((n) => n > 0);

export function RestorePanel(): JSX.Element {
  const contents = createSettled(useBackupContents());
  const [file, setFile] = createSignal<File | null>(null);
  const [secret, setSecret] = createSignal("");
  const [restoring, setRestoring] = createSignal(false);
  const [error, setError] = createSignal<string | null>(null);
  const [report, setReport] = createSignal<BackupImportReport | null>(null);

  const drop = useFileDrop(
    ([picked]) => {
      setFile(picked);
      setError(null);
      setReport(null);
    },
    () => !restoring(),
  );

  async function restore(): Promise<void> {
    const picked = file();
    if (!picked) return;
    setError(null);
    setReport(null);
    setRestoring(true);
    try {
      const limit = contents.value()?.maxFileBytes;
      if (limit !== undefined && picked.size > limit) {
        setError(
          `That file is too large to open here (at most ${bytes(limit)}).`,
        );
        return;
      }
      setReport(await importBackup(secret(), picked));
      setFile(null);
      setSecret("");
      toast.success("Backup restored.");
    } catch (err) {
      setError(
        isApiError(err)
          ? err.detail
          : "The browser couldn't read the file, or the connection to the backend dropped.",
      );
    } finally {
      setRestoring(false);
    }
  }

  async function askThenRestore(): Promise<void> {
    const agreed = await confirm({
      title: "Merge and restore this backup?",
      detail: `Everything in ${file()?.name ?? "the file"} that isn't here yet is added. What you already have is left as it is. If the recovery passphrase is wrong, nothing is written.`,
      confirmLabel: "Merge & restore",
    });
    if (agreed) await restore();
  }

  return (
    <Panel label="Restore">
      <Stack gap={4}>
        <Text variant="body" tone="dim">
          Merge a backup into this workspace. What you already have is skipped,
          never overwritten, so restoring the same file twice changes nothing. A
          thread that is already here is left whole, even if the backup has more
          of it. Restored threads come back at Auto, never Full.
        </Text>

        <div
          class={cx(
            "flex min-h-24 flex-col items-center justify-center gap-2 border border-dashed bg-raised p-4",
            drop.isDragging() ? "border-bright" : "border-line",
          )}
          {...drop.dropHandlers}
        >
          <Show
            when={file()}
            fallback={
              <Text variant="label" tone="dim">
                Drop a backup file here
              </Text>
            }
          >
            {(f) => (
              <Stack gap={1} class="items-center">
                <Text variant="label" tone="bright">
                  {f().name}
                </Text>
                <Text variant="micro" tone="dim">
                  {bytes(f().size)}
                </Text>
              </Stack>
            )}
          </Show>
          <Button
            variant="ghost"
            size="sm"
            disabled={restoring()}
            onClick={drop.openPicker}
          >
            Choose file
          </Button>
          <input
            {...HIDDEN_FILE_INPUT}
            {...drop.inputHandlers}
            ref={drop.bindInput}
            multiple={false}
            accept=".json"
          />
        </div>

        <Input
          label="Recovery passphrase"
          type="password"
          value={secret()}
          onInput={(e) => {
            setSecret(e.currentTarget.value);
            setError(null);
          }}
          placeholder="••••••••"
        />

        <Show when={error()}>
          {(reason) => (
            <ErrorState
              message="Couldn't restore the backup"
              hint={reason()}
              onRetry={() => void restore()}
            />
          )}
        </Show>
        <Show when={report()}>{(r) => <RestoreReport report={r()} />}</Show>

        <Button
          variant="default"
          leading="upload"
          onClick={() => void askThenRestore()}
          disabled={!file() || !secret() || restoring()}
        >
          {restoring() ? "Restoring…" : "Merge & restore"}
        </Button>
      </Stack>
    </Panel>
  );
}

function RestoreReport(props: { report: BackupImportReport }): JSX.Element {
  const partial = (): boolean =>
    anyOf(props.report.failed) || props.report.unknown.length > 0;
  return (
    <Stack gap={3}>
      <Row gap={2} align="center">
        <StatusFlag status={partial() ? "warn" : "nominal"} dot>
          {partial() ? "Partly restored" : "Restored"}
        </StatusFlag>
      </Row>
      <Text variant="caption" tone="dim">
        {`Added: ${summarize(props.report.imported)}`}
      </Text>
      <Text variant="caption" tone="dim">
        {`Already here: ${summarize(props.report.skipped)}`}
      </Text>
      <Show when={anyOf(props.report.failed)}>
        <Text variant="caption" tone="warn">
          {`Couldn't be restored: ${summarize(props.report.failed)}`}
        </Text>
      </Show>
      <Show when={props.report.unknown.length > 0}>
        <Text variant="caption" tone="warn">
          {`From a newer version, so left out: ${props.report.unknown.map(groupLabel).join(", ")}`}
        </Text>
      </Show>
      <Text variant="caption" tone="dim">
        Private threads and uploads aren't counted here. If this workspace has
        no PIN yet, set one to open them.
      </Text>
      <Button variant="primary" onClick={() => window.location.reload()}>
        Reload the app
      </Button>
    </Stack>
  );
}
