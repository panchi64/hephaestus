import { bytes, pad, sentenceCase } from "~/lib/format";
import type {
  BackupFile,
  BackupImportReport,
  BackupInclude,
  BackupManifestItem,
} from "./model";

const LABELS: Record<string, string> = {
  agents: "Agents",
  calendar: "Calendars and events",
  commands: "Workflows",
  memories: "Memories",
  preferences: "Preferences",
  settings: "Endpoints, search and projects",
  skills: "Skills and their files",
  threads: "Threads",
  uploads: "Uploads",
};

/** What a backup leaves behind, as the page lists it. */
export const NOT_INCLUDED = [
  "the secrets vault",
  "files in project folders",
  "files, previews and history in a thread's workspace",
  "messages still queued in a thread",
  "folders in the knowledge base",
  "earlier versions of skills and agents",
  "standing approvals and allowed sites",
  "permissions set for external tools",
  "routines",
  "plugins and mail accounts",
  "integrations and MCP servers",
  "access tokens and service credentials",
  "notifications",
  "usage and trace history",
];

/** A section's name as the operator reads it. */
export function groupLabel(section: BackupInclude): string {
  return LABELS[section] ?? sentenceCase(section);
}

/** How much a group holds: `12`, or `12 · 3.4 MB` where its files have sizes. */
export function groupAmount(item: BackupManifestItem): string {
  return item.size === null
    ? String(item.count)
    : `${item.count} · ${bytes(item.size)}`;
}

const NOTHING = "Nothing";

/** `{memories: 3, skills: 0}` → `Memories 3`, skipping the empty groups. */
export function summarize(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([name, n]) => `${groupLabel(name)} ${n}`);
  return parts.length > 0 ? parts.join(", ") : NOTHING;
}

/** A line about an export or a restore; `warn` marks one that says something is missing. */
export interface Note {
  text: string;
  tone: "dim" | "warn";
}

const GIB = 1024 ** 3;

/** What to know about a finished export before relying on it. */
export function exportNotes(file: BackupFile): Note[] {
  const memory = `${Math.max(1, Math.ceil(file.memoryNeeded / GIB))} GB of memory`;
  const notes: Note[] = [
    file.opensHere
      ? { text: `Restoring it takes a host with ${memory}.`, tone: "dim" }
      : {
          text: `This host can't restore a file this large. That takes one with ${memory}. For a smaller file, leave out Uploads.`,
          tone: "warn",
        },
  ];
  if (file.answering)
    notes.push({
      text: "An answer was still being written, so it isn't in the file. Export again once it's done to include it.",
      tone: "warn",
    });
  return notes;
}

/** What a restore did, line by line. */
export function reportNotes(report: BackupImportReport): Note[] {
  const notes: Note[] = [
    { text: `Added: ${summarize(report.imported)}`, tone: "dim" },
    { text: `Already here: ${summarize(report.skipped)}`, tone: "dim" },
  ];
  const warn = (text: string) => notes.push({ text, tone: "warn" });
  const failed = summarize(report.failed);
  if (failed !== NOTHING) warn(`Couldn't be restored: ${failed}`);
  if (report.privateFailed) warn("Some private items couldn't be restored.");
  if (report.subAgentsFailed)
    warn(
      "Some sub-agent threads couldn't be restored. A thread that is already here doesn't get sub-agents it never had here.",
    );
  if (report.unknown.length > 0)
    warn(
      `Not in this version, so left out: ${report.unknown.map((name) => sentenceCase(name)).join(", ")}`,
    );
  if (report.partlyRead.length > 0)
    warn(
      `Restored without details this version doesn't have: ${report.partlyRead.map(groupLabel).join(", ")}`,
    );
  if (report.releasedPrivate)
    warn(
      "A restored thread used a file that is private here. The file stays private, so the thread no longer shows it.",
    );
  if (report.movedToPrivate > 0) {
    const files =
      report.movedToPrivate === 1
        ? "1 file here is now private, because only private threads use it."
        : `${report.movedToPrivate} files here are now private, because only private threads use them.`;
    notes.push({ text: files, tone: "dim" });
  }
  return notes;
}

/** Whether something in what these notes describe is missing. */
export const isPartial = (notes: Note[]): boolean =>
  notes.some((note) => note.tone === "warn");

/** Named for the local day it was taken. */
export function backupFileName(at: Date): string {
  const day = [
    at.getFullYear(),
    pad(at.getMonth() + 1, 2),
    pad(at.getDate(), 2),
  ].join("-");
  return `hephaestus-backup-${day}.json`;
}
