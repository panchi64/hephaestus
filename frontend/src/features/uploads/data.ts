import { query, revalidate } from "@solidjs/router";
import { createEffect, createMemo, createStore, type Accessor } from "solid-js";
import type { ComposerAttachment, ComposerAttachmentsApi } from "~/ui";
import { withPrivateAccess } from "~/features/private";
import { api, isApiError } from "~/lib/api";
import { createSettled, type Settled } from "~/lib/settled";
import { usePoll } from "~/lib/usePoll";
import type { Upload, UploadStatus } from "./model";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

interface UploadSummaryOut {
  id: string;
  filename: string;
  mime: string;
  sizeBytes: number;
  status: UploadStatus;
  vision: boolean;
  extractor: string | null;
  hasText: boolean;
  note: string | null;
  kbExcluded: boolean;
  createdAt: string;
  updatedAt: string;
}

interface UploadOut {
  id: string;
  filename: string;
  mime: string;
  sizeBytes: number;
  status: UploadStatus;
  vision: boolean;
  extractor: string | null;
  extractedText: string | null;
  note: string | null;
  kbExcluded: boolean;
  createdAt: string;
  updatedAt: string;
}

function toUpload(dto: UploadSummaryOut): Upload {
  return {
    id: dto.id,
    name: dto.filename,
    mime: dto.mime,
    sizeBytes: dto.sizeBytes,
    status: dto.status,
    vision: dto.vision,
    extractor: dto.extractor ?? undefined,
    note: dto.note ?? undefined,
    kbExcluded: dto.kbExcluded,
  };
}

function toUploadDetail(dto: UploadOut): Upload {
  return {
    id: dto.id,
    name: dto.filename,
    mime: dto.mime,
    sizeBytes: dto.sizeBytes,
    status: dto.status,
    vision: dto.vision,
    extractor: dto.extractor ?? undefined,
    note: dto.note ?? undefined,
    extractedText: dto.extractedText ?? "",
    kbExcluded: dto.kbExcluded,
  };
}

/* ── List (the seam) ──────────────────────────────────────────────────────── */

async function fetchUploads(): Promise<Upload[]> {
  const rows = await api.get<UploadSummaryOut[]>("/uploads");
  return rows.map(toUpload);
}

// The query cache is the one shared list for every consumer (the composer's chips, the
// sent-message attachments), so they don't each spin a duplicate `/uploads` fetch.
const getUploads = query(fetchUploads, "uploads");

export function useUploads(): Accessor<Upload[]> {
  return createMemo(() => getUploads());
}

/** The list for a consumer that must not wait on it; never waits. */
export function useUploadsSettled(): Settled<Upload[]> {
  return createSettled(useUploads());
}

/** Invalidate the list after a mutation (or while polling in-flight extractions). */
export function refreshUploads(): void {
  revalidate(getUploads.key);
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

/** The upload form. A private chat's composer files its uploads private. */
export function uploadForm(file: File, isPrivate: boolean): FormData {
  const form = new FormData();
  form.append("file", file, file.name);
  if (isPrivate) form.append("private", "true");
  return form;
}

/** Upload one file. Returns the created (or recognized-duplicate) upload. A private
 *  file's bytes are refused while the area is locked, so that asks for the PIN. */
async function uploadFile(file: File, isPrivate: boolean): Promise<Upload> {
  const dto = await withPrivateAccess(() =>
    api.postForm<UploadOut>("/uploads", uploadForm(file, isPrivate)),
  );
  refreshUploads();
  return toUploadDetail(dto);
}

async function retryUpload(id: string): Promise<void> {
  await api.post(`/uploads/${id}/retry`);
  refreshUploads();
}

/** Include or exclude a file's text from the knowledge base / retrieval corpus. */
async function setUploadKbExcluded(id: string, value: boolean): Promise<void> {
  await api.patch(`/uploads/${id}`, { kbExcluded: value });
  refreshUploads();
}

/* ── Composer attachments controller ──────────────────────────────────────────
   The shared Composer (`~/ui`) owns the attachment chips but can't reach this
   seam, so it takes this controller from the feature layer. Files upload the
   instant they're picked or dropped; the chat message only references the
   resulting upload ids, and each chip polls its extraction progress. */

/** Map an upload's lifecycle to the chip's coarser status. */
function toAttachmentStatus(
  status: UploadStatus,
): ComposerAttachment["status"] {
  if (status === "done") return "ready";
  if (status === "error") return "error";
  return "extracting";
}

/** The backend holds each file in memory while it stores it, so an album goes a few at a time. */
const UPLOADS_AT_ONCE = 4;

/** Runs what it is given at most `most` at a time, the rest in the order they came. */
export function limited(
  most: number,
): <T>(work: () => Promise<T>) => Promise<T> {
  const waiting: (() => void)[] = [];
  let running = 0;
  return async (work) => {
    if (running >= most)
      await new Promise<void>((resolve) => waiting.push(resolve));
    else running += 1;
    try {
      return await work();
    } finally {
      const next = waiting.shift();
      if (next) next();
      else running -= 1;
    }
  };
}

/** The backend's own words for a failure, when an error carries any. */
function failureReason(err: unknown): string | undefined {
  return isApiError(err) ? err.detail : undefined;
}

/**
 * Build a Composer attachment controller. `attach` uploads each file immediately
 * and tracks it as a chip; a single interval polls any still-extracting upload
 * until it settles. Toggling KB membership and removing are relayed to the seam.
 * `snapshot`/`restore` let the Composer put a message's files back when its send
 * is refused, and `retry` re-runs a failed chip. Bind once per composer; the poll
 * cleans itself up with the owning component. `isPrivate` says whether the composer
 * writes to a private chat, read at each upload.
 */
export function createComposerAttachments(
  isPrivate: () => boolean = () => false,
): ComposerAttachmentsApi {
  const [items, setItems] = createStore<ComposerAttachment[]>([]);
  // The store proxy is itself reactive; the Composer reads it through this
  // accessor so its `For`/derivations track adds, removes, and field changes.
  const accessor: Accessor<ComposerAttachment[]> = () => items;

  const patch = (id: string, fn: (a: ComposerAttachment) => void): void => {
    setItems((list) => {
      const a = list.find((x) => x.id === id);
      if (a) fn(a);
    });
  };

  // Track extraction off the shared uploads *list* — its summaries already carry
  // `status` with no extracted-text decrypt, so a chip's progress costs the same
  // one cheap list read every consumer shares, never a per-file detail
  // GET that would decrypt the whole document just to read a status enum.
  const uploads = createSettled(useUploads()).value;
  const listing = createMemo(() => {
    const rows = uploads();
    return rows && new Map(rows.map((u) => [u.id, u]));
  });
  // Extracting chips the latest list left out (a private file while the area is locked)
  // stop driving the poll until a re-read lists them; every upload and retry re-reads.
  const inFlight = createMemo(() => {
    const index = listing();
    return items.some(
      (a) => a.status === "extracting" && (!index || index.has(a.id)),
    );
  });

  createEffect(
    () => {
      const index = listing();
      if (!index) return [];
      return items.flatMap((a) => {
        const row = a.status === "extracting" ? index.get(a.id) : undefined;
        return row ? [{ id: a.id, row }] : [];
      });
    },
    (landed) => {
      for (const { id, row } of landed)
        patch(id, (x) => {
          x.status = toAttachmentStatus(row.status);
          x.kbExcluded = row.kbExcluded ?? false;
          // A failed extraction explains itself in `note` ("could not read the
          // file"); the chip shows it rather than a bare "Failed".
          x.error = x.status === "error" ? row.note : undefined;
        });
    },
  );

  // Refresh the list only while something is extracting, so an idle composer
  // issues no polling traffic at all. It runs in a hidden tab too: a held send waits on it.
  usePoll(refreshUploads, 1500, { while: inFlight });

  // A chip whose POST never landed has no server row to retry, so the file itself is
  // kept against its provisional id until the upload succeeds.
  const unsent = new Map<string, File>();
  const inTurn = limited(UPLOADS_AT_ONCE);

  const startUpload = (tempId: string, file: File): void => {
    unsent.set(tempId, file);
    const filedPrivate = isPrivate();
    void inTurn(() => uploadFile(file, filedPrivate))
      .then((u) => {
        unsent.delete(tempId);
        patch(tempId, (x) => {
          x.id = u.id;
          x.name = u.name;
          x.status = toAttachmentStatus(u.status);
          x.kbExcluded = u.kbExcluded ?? false;
          x.error = x.status === "error" ? u.note : undefined;
        });
      })
      .catch((err: unknown) =>
        patch(tempId, (x) => {
          x.status = "error";
          x.error = failureReason(err);
        }),
      );
  };

  const attach = (files: File[]): void => {
    for (const file of files) {
      // A provisional chip id keyed off the uploading file, swapped for the real
      // upload id once the POST resolves. Lets the chip show "UPLOADING" instantly.
      const tempId = `pending-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      setItems((list) => {
        list.push({
          id: tempId,
          name: file.name,
          status: "uploading",
          kbExcluded: false,
        });
      });
      startUpload(tempId, file);
    }
  };

  const retry = (id: string): void => {
    const current = items.find((a) => a.id === id);
    if (current?.status !== "error") return;
    const file = unsent.get(id);
    if (file) {
      // The POST itself failed: there is nothing server-side to retry, so upload
      // the same file again under the same chip.
      patch(id, (x) => {
        x.status = "uploading";
        x.error = undefined;
      });
      startUpload(id, file);
      return;
    }
    // The file landed but extraction failed: the backend re-runs it, and the list
    // poll carries the chip from extracting to wherever it ends up.
    patch(id, (x) => {
      x.status = "extracting";
      x.error = undefined;
    });
    void retryUpload(id).catch((err: unknown) =>
      patch(id, (x) => {
        x.status = "error";
        x.error = failureReason(err);
      }),
    );
  };

  const remove = (id: string): void => {
    unsent.delete(id);
    setItems((list) => list.filter((a) => a.id !== id));
  };

  // The Composer only snapshots a message whose files have all settled — a send with
  // any still in flight is held until they land — so a restore puts back finished
  // chips, and nothing in it needs an upload's outcome replayed.
  const snapshot = (): ComposerAttachment[] => items.map((a) => ({ ...a }));

  const restore = (saved: ComposerAttachment[]): void => {
    setItems(() => saved.map((a) => ({ ...a })));
  };

  const add = (returned: ComposerAttachment[]): void => {
    setItems((list) => {
      list.push(...returned.map((a) => ({ ...a })));
    });
  };

  const toggleKbExcluded = (id: string): void => {
    const current = items.find((a) => a.id === id);
    if (!current) return;
    const previous = current.kbExcluded;
    const next = !previous;
    patch(id, (x) => {
      x.kbExcluded = next; // optimistic echo
    });
    void setUploadKbExcluded(id, next).catch(() =>
      patch(id, (x) => {
        x.kbExcluded = previous;
      }),
    );
  };

  const clear = (): void => {
    // The failed files kept for a retry go with their chips.
    unsent.clear();
    setItems(() => []);
  };

  return {
    items: accessor,
    attach,
    remove,
    toggleKbExcluded,
    clear,
    snapshot,
    restore,
    add,
    retry,
  };
}
