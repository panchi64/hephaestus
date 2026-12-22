import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { ensureUnlocked, isPrivateLocked } from "~/features/private";
import { api } from "~/lib/api";
import type {
  BackupContents,
  BackupImportReport,
  BackupInclude,
  BackupManifest,
} from "./model";

/* ── Manifest + contents (the seam) ───────────────────────────────────────── */

const getLastBackup = query(
  () => api.get<BackupManifest | null>("/backup/manifest"),
  "backup-manifest",
);
const getBackupContents = query(
  () => api.get<BackupContents>("/backup/contents"),
  "backup-contents",
);

export function refreshBackup(): void {
  revalidate([getLastBackup.key, getBackupContents.key]);
}

/** The last export that was sent in full, or null if there never was one. */
export function useLastBackup(): Accessor<BackupManifest | null> {
  return createMemo(() => getLastBackup());
}

/** The groups that actually exist on this host and their current counts. The
 *  export checklist is rendered from this, never from a hardcoded list. */
export function useBackupContents(): Accessor<BackupContents> {
  return createMemo(() => getBackupContents());
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

/** The backup file, sealed under `secret` alone, which is stored nowhere. A Blob, since a
 *  large file doesn't fit in one JavaScript string. Undefined when the backend wanted the
 *  Private area open and the operator dismissed the PIN prompt.
 *
 *  Asks through `ensureUnlocked`, not `withPrivateAccess`: a workspace a backup was
 *  restored into may have no PIN yet, and then the prompt has to choose one. */
export async function exportBackup(
  secret: string,
  include: BackupInclude[],
): Promise<Blob | undefined> {
  const request = () => api.postForBlob("/backup/export", { secret, include });
  let file: Blob;
  try {
    file = await request();
  } catch (err) {
    if (!isPrivateLocked(err)) throw err;
    if (!(await ensureUnlocked())) return undefined;
    file = await request();
  }
  refreshBackup();
  return file;
}

/** The upload form: the file as it is on disk, and the passphrase in the body, where no
 *  log records it. */
export function importForm(secret: string, file: File): FormData {
  const form = new FormData();
  form.append("secret", secret);
  form.append("file", file, file.name);
  return form;
}

/**
 * Merge a backup file into this host. Never an overwrite: records that already exist
 * are skipped, so importing the same file twice changes nothing the second time.
 * A wrong secret answers 400, a malformed file 422, an oversized one 413.
 */
export async function importBackup(
  secret: string,
  file: File,
): Promise<BackupImportReport> {
  const report = await api.postForm<BackupImportReport>(
    "/backup/import",
    importForm(secret, file),
  );
  refreshBackup();
  return report;
}
