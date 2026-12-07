import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import type { DraftRow } from "~/features/library";
import { api, downloadContent, isApiError } from "~/lib/api";
import { createSettled, type Settled } from "~/lib/settled";
import type { DescribedItem } from "./builtin";
import {
  pluginDescription,
  type Plugin,
  type PluginFile,
  type PluginManifest,
  type PluginSecret,
  type PluginSource,
  type PluginTool,
  type PluginVersion,
  type Sensitivity,
} from "./model";

/* ── Backend DTO → seam type ──────────────────────────────────────────────── */

export interface ToolOut {
  name: string;
  description: string;
  sensitivity: Sensitivity;
  parameters: Record<string, unknown>;
}

export interface ManifestOut {
  description: string;
  requirements: string[];
  egress: string[];
  secrets: Record<string, string>;
  tools: ToolOut[];
  /** Absent from older payloads. */
  agents?: string[];
  skills?: string[];
  routines?: string[];
  /** Every contribution by type key, as each type describes its items. */
  contributions?: Record<string, DescribedItem[]>;
}

export interface PluginOut {
  id: string;
  name: string;
  source: PluginSource;
  published: boolean;
  active: ManifestOut | null;
  draft: ManifestOut | null;
  created_at: string;
  updated_at: string;
}

export interface PluginFileOut {
  path: string;
  content: string | null;
  size_bytes: number;
}

export interface PluginSecretOut {
  name: string;
  domain: string;
  is_set: boolean;
}

function toTool(dto: ToolOut): PluginTool {
  return {
    name: dto.name,
    description: dto.description,
    sensitivity: dto.sensitivity,
    parameters: dto.parameters,
  };
}

export function toManifest(dto: ManifestOut): PluginManifest {
  return {
    description: dto.description,
    requirements: dto.requirements,
    egress: dto.egress,
    secrets: dto.secrets,
    tools: dto.tools.map(toTool),
    agents: dto.agents ?? [],
    skills: dto.skills ?? [],
    routines: dto.routines ?? [],
    windows: (dto.contributions?.windows ?? []).map((w) => String(w.name)),
  };
}

export function toPlugin(dto: PluginOut): Plugin {
  const active = dto.active ? toManifest(dto.active) : null;
  const draft = dto.draft ? toManifest(dto.draft) : null;
  return {
    id: dto.id,
    name: dto.name,
    description: pluginDescription(active, draft),
    source: dto.source,
    published: dto.published,
    active,
    draft,
    createdAt: dto.created_at,
    updatedAt: dto.updated_at,
  };
}

export function toPluginFile(dto: PluginFileOut): PluginFile {
  return { path: dto.path, content: dto.content, sizeBytes: dto.size_bytes };
}

export function toPluginSecret(dto: PluginSecretOut): PluginSecret {
  return { name: dto.name, domain: dto.domain, isSet: dto.is_set };
}

const base = (id: string): string => `/plugins/${encodeURIComponent(id)}`;

export function filesPath(id: string, version: PluginVersion): string {
  return `${base(id)}/files?version=${version}`;
}

/* ── List ─────────────────────────────────────────────────────────────────── */

const getPlugins = query(
  async (): Promise<Plugin[]> =>
    (await api.get<PluginOut[]>("/plugins")).map(toPlugin),
  "plugins:list",
);

export function usePlugins(): Accessor<Plugin[]> {
  return createMemo(() => getPlugins());
}

/* ── Detail ───────────────────────────────────────────────────────────────── */

async function fetchPlugin(id: string): Promise<Plugin | undefined> {
  try {
    return toPlugin(await api.get<PluginOut>(base(id)));
  } catch (err) {
    if (isApiError(err) && err.status === 404) return undefined;
    throw err;
  }
}

const getPlugin = query(fetchPlugin, "plugins:detail");

const getPluginFiles = query(
  async (id: string, version: PluginVersion): Promise<PluginFile[]> =>
    (await api.get<PluginFileOut[]>(filesPath(id, version))).map(toPluginFile),
  "plugins:files",
);

function refreshAll(): void {
  revalidate([getPlugins.key, getPlugin.key, getPluginFiles.key]);
}

/** Resolves `undefined` for an unknown id. */
export function usePluginDetail(
  id: Accessor<string>,
): Accessor<Plugin | undefined> {
  return createMemo(() => getPlugin(id()));
}

/** Refetches the open plugin after a change made outside this module. */
export function refreshPluginDetail(): void {
  refreshAll();
}

export function usePluginFiles(
  id: Accessor<string>,
  version: Accessor<PluginVersion>,
): Accessor<PluginFile[]> {
  return createMemo(() => getPluginFiles(id(), version()));
}

/** The files for a view that keeps showing while the version toggles; never waits. */
export function usePluginFilesSettled(
  id: Accessor<string>,
  version: Accessor<PluginVersion>,
): Settled<PluginFile[]> {
  return createSettled(usePluginFiles(id, version));
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

async function act(path: string): Promise<Plugin> {
  const dto = await api.post<PluginOut>(path);
  refreshAll();
  return toPlugin(dto);
}

export function publishPlugin(id: string): Promise<Plugin> {
  return act(`${base(id)}/publish`);
}

export function unpublishPlugin(id: string): Promise<Plugin> {
  return act(`${base(id)}/unpublish`);
}

/** The plugin without its draft, or null when it had never been published and
 *  so was deleted with the draft. */
export async function discardDraft(id: string): Promise<Plugin | null> {
  const dto = await api.del<PluginOut | undefined>(`${base(id)}/draft`);
  refreshAll();
  return dto ? toPlugin(dto) : null;
}

export async function deletePlugin(id: string): Promise<void> {
  await api.del(base(id));
  refreshAll();
}

/** Import a zip. The result is always a draft. */
export async function importPlugin(file: File): Promise<Plugin> {
  const form = new FormData();
  form.append("file", file, file.name);
  const dto = await api.postForm<PluginOut>("/plugins/import", form);
  refreshAll();
  return toPlugin(dto);
}

/** Download the draft if there is one, else the active version, as a zip. */
export async function exportPlugin(
  id: string,
  name: string,
  version: "current" | "active" = "current",
): Promise<void> {
  await downloadContent(`${base(id)}/export?version=${version}`, `${name}.zip`);
}

/* ── Secrets ──────────────────────────────────────────────────────────────── */

const getPluginSecrets = query(
  async (id: string): Promise<PluginSecret[]> =>
    (await api.get<PluginSecretOut[]>(`${base(id)}/secrets`)).map(
      toPluginSecret,
    ),
  "plugins:secrets",
);

export function usePluginSecrets(
  id: Accessor<string>,
): Accessor<PluginSecret[]> {
  return createMemo(() => getPluginSecrets(id()));
}

/** The stored-secret list for a form that is already on screen; never waits. */
export function usePluginSecretsSettled(
  id: Accessor<string>,
): Settled<PluginSecret[]> {
  return createSettled(usePluginSecrets(id));
}

export function refreshSecrets(): void {
  revalidate(getPluginSecrets.key);
}

/** The value is write-only; the backend never returns it. */
export async function setPluginSecret(
  id: string,
  name: string,
  value: string,
  domain?: string,
): Promise<void> {
  await api.put(
    `${base(id)}/secrets/${encodeURIComponent(name)}`,
    domain ? { value, domain } : { value },
  );
  refreshSecrets();
}

export async function deletePluginSecret(
  id: string,
  name: string,
): Promise<void> {
  await api.del(`${base(id)}/secrets/${encodeURIComponent(name)}`);
  refreshSecrets();
}

/* ── Drafts Talos wrote (~/drafts/plugins) ────────────────────────────────── */

const getPluginDrafts = query(
  () => api.get<DraftRow[]>("/plugins/drafts"),
  "plugins:drafts",
);

function refreshDrafts(): void {
  revalidate(getPluginDrafts.key);
}

export function usePluginDrafts(): Accessor<DraftRow[]> {
  return createMemo(() => getPluginDrafts());
}

/** Publish what Talos drafted as that plugin's version. */
export async function publishPluginDraft(
  name: string,
  digest: string,
): Promise<Plugin> {
  const dto = await api.post<PluginOut>(
    `/plugins/drafts/${encodeURIComponent(name)}/publish`,
    { digest },
  );
  refreshDrafts();
  refreshAll();
  return toPlugin(dto);
}

export async function discardPluginDraft(name: string): Promise<void> {
  await api.del(`/plugins/drafts/${encodeURIComponent(name)}`);
  refreshDrafts();
}

/* ── Errors ───────────────────────────────────────────────────────────────── */

export function pluginErrorMessage(err: unknown, fallback: string): string {
  return isApiError(err) ? err.detail : fallback;
}
