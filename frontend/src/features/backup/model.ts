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
  /** What stays behind whatever is chosen, in the operator's words. */
  notIncluded: string[];
  /** The largest file an import takes. */
  maxFileBytes: number;
}

/** A finished export, and what the operator should know before relying on it. */
export interface BackupFile {
  blob: Blob;
  /** Whether this host has the memory to restore it. */
  opensHere: boolean;
  /** The memory a host needs to restore it, in bytes. */
  memoryNeeded: number;
  /** An answer was under way while it was taken, so that answer isn't in it. */
  answering: boolean;
}

/** What a merge did, per section. */
export interface BackupImportReport {
  imported: Record<string, number>;
  /** Already here, so left alone. */
  skipped: Record<string, number>;
  /** In the file but not restorable. */
  failed: Record<string, number>;
  /** Private threads or uploads weren't restorable. Never a count. */
  privateFailed: boolean;
  /** Sub-agent threads weren't added under a thread that is already here. */
  subAgentsFailed: boolean;
  /** Tables the file carried that this build doesn't have. */
  unknown: string[];
  /** Groups whose rows carried details this build doesn't have. */
  partlyRead: string[];
  /** Files that were in the library here and are now private. */
  movedToPrivate: number;
  /** Restored threads no longer attach a file that is private here. */
  releasedPrivate: boolean;
}
