/** Backup / restore feature data contracts. */

export interface BackupManifestItem {
  name: string;
  /** Private threads and uploads are backed up but never counted, here or in `size`. */
  count: number;
  /** Total bytes, for a group whose files have sizes. */
  size: number | null;
}

export interface BackupManifest {
  createdAt: string;
  items: BackupManifestItem[];
}

/** A selectable backup section. An open string rather than a union: the backend
 *  discovers the groups from its own models and reports them on `/backup/contents`. */
export type BackupInclude = string;

/** What an export would contain if taken right now. */
export interface BackupContents {
  sections: BackupInclude[];
  items: BackupManifestItem[];
  /** The largest file an import takes. */
  maxFileBytes: number;
}

/** What a merge did, per section. */
export interface BackupImportReport {
  imported: Record<string, number>;
  /** Already here, so left alone. */
  skipped: Record<string, number>;
  /** In the file but not restorable. */
  failed: Record<string, number>;
  /** Groups the file carried that this build has no table for. */
  unknown: string[];
}
