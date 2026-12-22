import { bytes, pad, sentenceCase } from "~/lib/format";
import type { BackupInclude, BackupManifestItem } from "./model";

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
  "routines",
  "plugins and mail accounts",
  "integrations and MCP servers",
  "access tokens and service credentials",
  "notifications",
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

/** `{memories: 3, skills: 0}` → `Memories 3`, skipping the empty groups. */
export function summarize(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([name, n]) => `${groupLabel(name)} ${n}`);
  return parts.length > 0 ? parts.join(", ") : "Nothing";
}

/** Named for the local day it was taken. */
export function backupFileName(at: Date): string {
  const day = [
    at.getFullYear(),
    pad(at.getMonth() + 1, 2),
    pad(at.getDate(), 2),
  ].join("-");
  return `hephaestus-backup-${day}.json`;
}
