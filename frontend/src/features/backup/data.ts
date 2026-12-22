import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import {
  ensureUnlocked,
  isPrivateLocked,
  pinSet,
  refreshPrivateStatus,
} from "~/features/private";
import { api } from "~/lib/api";
import type {
  BackupContents,
  BackupFile,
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

/** Run `request`, and once more after the PIN prompt if the backend wanted the Private area
 *  open. Undefined when the operator dismissed the prompt.
 *
 *  Asks through `ensureUnlocked`, not `withPrivateAccess`: a workspace a backup was
 *  restored into may have no PIN yet, and then the prompt has to choose one. */
async function askingForPin<T>(
  request: () => Promise<T>,
): Promise<T | undefined> {
  try {
    return await request();
  } catch (err) {
    if (!isPrivateLocked(err)) throw err;
    return (await ensureUnlocked()) ? request() : undefined;
  }
}

/** The backup file, sealed under `secret` alone, which is stored nowhere. A Blob, since a
 *  large file doesn't fit in one JavaScript string. Undefined when the operator dismissed
 *  the PIN prompt. */
export async function exportBackup(
  secret: string,
  include: BackupInclude[],
): Promise<BackupFile | undefined> {
  const response = await askingForPin(() =>
    api.postForResponse("/backup/export", { secret, include }),
  );
  if (!response) return undefined;
  const about = response.headers;
  const file = {
    blob: await response.blob(),
    opensHere: about.get("X-Backup-Opens-Here") !== "false",
    memoryNeeded: Number(about.get("X-Backup-Memory-Needed")),
    answering: about.get("X-Backup-Answering") === "true",
  };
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
 * A wrong secret answers 400, a malformed file 422, an oversized one 413. Undefined when the
 * operator dismissed the PIN prompt.
 *
 * The lock is read before the file is sent: a browser reports an upload refused partway as a
 * dropped connection, not as the refusal.
 */
export async function importBackup(
  secret: string,
  file: File,
): Promise<BackupImportReport | undefined> {
  await refreshPrivateStatus();
  if (pinSet() && !(await ensureUnlocked())) return undefined;
  const report = await askingForPin(() =>
    api.postForm<BackupImportReport>(
      "/backup/import",
      importForm(secret, file),
    ),
  );
  if (report) refreshBackup();
  return report;
}
