import {
  createEffect,
  createMemo,
  isPending,
  Show,
  type Accessor,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { api, useAuthedBlobUrl } from "~/lib/api";
import { createSettled } from "~/lib/settled";
import { EmptyState, Resource } from "~/ui";
import { snapshotFilePath } from "../data";
import type { SnapshotFile, ViewSnapshotRef } from "../model";
import { pickEntryHtml } from "../viewport/viewItems";
import { createDownloadSlot } from "../viewport/downloadRegistry";
import { SandboxedFrame } from "./SandboxedFrame";

/**
 * Renders a workspace snapshot's PREVIEW — its entry HTML page (index.html, else the
 * first HTML file) rendered in an opaque-origin sandboxed iframe. A snapshot is a
 * static capture, not a live server, so assets resolve from the captured bytes. When
 * the snapshot has no HTML page there is nothing to render; the operator uses CODE to
 * browse its files instead. The file list is owned by the stage and passed in, so
 * flipping PREVIEW/CODE doesn't refetch it.
 */
export function ViewSnapshotPreview(props: {
  snapshot: ViewSnapshotRef;
  files: Accessor<SnapshotFile[]>;
  /** Retries the owning stage's file-list fetch, so a failed list load can be
   *  retried in place. */
  onRetryFiles?: () => void;
  /** Manual reload nonce — bumping it reloads the framed entry page in place. */
  reloadKey: number;
  /** Operator zoom step (-2..+2), applied as whole-page scale on the frame. */
  fontStep?: number;
}): JSX.Element {
  return (
    <Resource
      data={props.files}
      onRetry={props.onRetryFiles}
      loadingLabel="Loading preview"
      errorMessage="Couldn't load this version"
    >
      {(list) => (
        <Show
          when={pickEntryHtml(list())}
          fallback={
            <EmptyState
              message="No preview"
              hint="This version has no HTML page. Choose Code to browse its files."
            />
          }
        >
          {(entry) => (
            <EntryFrame
              snapshotId={props.snapshot.snapshotId}
              entry={entry()}
              reloadKey={props.reloadKey}
              fontStep={props.fontStep}
            />
          )}
        </Show>
      )}
    </Resource>
  );
}

function EntryFrame(props: {
  snapshotId: string;
  entry: string;
  reloadKey: number;
  fontStep?: number;
}): JSX.Element {
  const renderUrl = useAuthedBlobUrl(() =>
    snapshotFilePath(props.snapshotId, props.entry),
  );

  // Arm the panel-level download button with the entry page's raw bytes — the
  // blob-URL hook above only exposes an object URL (for the iframe `src`), so this
  // fetches the same content separately, once per entry path.
  const entryBlob = createMemo(() =>
    api.getBlob(snapshotFilePath(props.snapshotId, props.entry)),
  );
  const downloadable = createSettled(entryBlob);
  const armDownload = createDownloadSlot("view");
  // The settled blob is the previous entry's while the next one loads or after it
  // fails, so the button stands down rather than offer it under the new name.
  createEffect(
    () => ({
      name: props.entry,
      blob:
        isPending(() => entryBlob()) || downloadable.failed()
          ? undefined
          : downloadable.value(),
    }),
    ({ name, blob }) => {
      armDownload(blob ? { name, getBlob: async () => blob } : null);
    },
  );

  return (
    <Resource
      data={renderUrl}
      loadingLabel="Loading preview"
      errorMessage="Couldn't render this version"
    >
      {(url) => (
        <Show when={url()}>
          {(src) => (
            <SandboxedFrame
              src={src()}
              title={props.entry}
              reloadKey={props.reloadKey}
              fontStep={props.fontStep}
            />
          )}
        </Show>
      )}
    </Resource>
  );
}
