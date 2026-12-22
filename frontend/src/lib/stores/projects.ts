/** The operator's projects and which one is active, for the rail's switcher, the Projects
 *  section and the composer's project picker.
 *
 *  The selection is the backend's: it persists what is activated and answers with the whole
 *  listing. What lives here is the echo, and the scope header the client sends
 *  (`~/lib/api/projectScope`), which the backend interprets on every request.
 *
 *  No active project is a real state: the operator sees their unfiled work. Activating one
 *  adds its items to the unfiled ones. */

import {
  createEffect,
  createMemo,
  createRoot,
  createSignal,
  onFlush,
  type Accessor,
} from "solid-js";
import { api } from "~/lib/api";
import {
  ALL_PROJECTS,
  getProjectScope,
  setProjectScope,
} from "~/lib/api/projectScope";
import { createSettled } from "~/lib/settled";
import { useSession } from "~/lib/stores/session";

/** The git facts, re-probed by the backend on every listing. */
export interface ProjectRepo {
  exists: boolean;
  isGitRepo: boolean;
  /** Null when the path is not a repo — distinct from 0, which means a clean tree. */
  uncommittedChanges: number | null;
  currentBranch: string | null;
}

export interface Project {
  id: string;
  name: string;
  rootPath: string;
  gitInitialized: boolean;
  baseRef: string;
  archived: boolean;
  createdAt: string;
  lastOpenedAt: string;
  repo: ProjectRepo;
}

interface ProjectsDTO {
  projects: Project[];
  activeId: string | null;
}

async function fetchProjects(): Promise<ProjectsDTO> {
  return api.get<ProjectsDTO>("/projects");
}

/** The operator can pick again while an activation is in the air. Only the newest pick may
 *  adopt its answer, or a slow first one would re-scope the app to a project they left. */
let picks = 0;
/** Activations still in the air. */
let activations = 0;

/** The selected project if the listing shows it: an archived one is left out. */
const listed = (dto: ProjectsDTO): string | null =>
  dto.projects.some((p) => p.id === dto.activeId) ? dto.activeId : null;

/** The selection last asked to be cleared. Asked until the backend answers, and then not
 *  again, since the answer brings a listing that would repeat it if the backend kept it. */
let clearing: string | null = null;
function clearSelection(unlisted: string | null): void {
  if (unlisted === clearing || activations > 0) return;
  clearing = unlisted;
  if (unlisted !== null) void select(null).catch(() => undefined);
}

const store = createRoot(() => {
  const session = useSession();

  const [tick, setTick] = createSignal(1);
  const data = createMemo(async (): Promise<ProjectsDTO | undefined> => {
    if (!session.isAuthenticated) return undefined;
    tick();
    return fetchProjects();
  });
  // For the readers that must not wait on a fetch (the rail, the switcher).
  const listing = createSettled(data);

  // A local echo, so the switcher moves at click speed. It follows the stored selection
  // even while unscoped, since that is what leaving "All projects" goes back to.
  const [activeId, setActiveId] = createSignal<string | null>(null);
  // Not the same as nothing being active: the backend reads an absent header as "use the
  // stored selection". Seeded from the saved header, so a reload keeps "All projects".
  const [unscoped, setUnscoped] = createSignal(
    getProjectScope() === ALL_PROJECTS,
  );

  createEffect(
    () => ({ dto: listing.value(), unscoped: unscoped() }),
    ({ dto, unscoped }) => {
      // A listing fetched before an activation describes the selection being left. The
      // activation reads a fresh one when it lands.
      if (!dto || activations > 0) return;
      const selected = listed(dto);
      setActiveId(selected);
      if (!unscoped) setProjectScope(selected);
      // Archived, here or in another window, while it was selected. The backend keeps the
      // selection, and would file and filter by a project no surface shows.
      const unlisted = selected === null ? dto.activeId : null;
      onFlush(() => clearSelection(unlisted));
    },
  );

  return {
    data,
    listing: listing.value,
    failed: listing.failed,
    error: listing.error,
    setTick,
    activeId,
    setActiveId,
    unscoped,
    setUnscoped,
  };
});

/** The listing as an async read, for a `Loading` boundary. */
export function useProjects(): Accessor<ProjectsDTO | undefined> {
  return store.data;
}

/** The last listing that landed, or undefined before the first one; never waits. */
export function projectsListing(): ProjectsDTO | undefined {
  return store.listing();
}

/** Whether the latest listing fetch failed. */
export function projectsFailed(): boolean {
  return store.failed();
}

/** What that fetch failed with; undefined once one succeeds. */
export function projectsError(): unknown {
  return store.error();
}

export function activeProjectId(): string | null {
  return store.unscoped() ? null : store.activeId();
}

export function isUnscoped(): boolean {
  return store.unscoped();
}

/** The active project's full record, or null when nothing is active. */
export function activeProject(): Project | null {
  const id = activeProjectId();
  if (!id) return null;
  return store.listing()?.projects.find((p) => p.id === id) ?? null;
}

export function refreshProjects(): void {
  store.setTick((n) => n + 1);
}

/** Take the selection from a listing a write returned. */
function adopt(dto: ProjectsDTO): void {
  const selected = listed(dto);
  store.setActiveId(selected);
  setProjectScope(store.unscoped() ? ALL_PROJECTS : selected);
}

/** Switch the active project, or pass `null` to clear it. Rejects only if this is still the
 *  newest pick: a superseded one's failure is no longer news. */
export function setActiveProject(projectId: string | null): Promise<void> {
  store.setUnscoped(false);
  return select(projectId);
}

/** Move the stored selection, whether or not "All projects" lies over it. */
async function select(projectId: string | null): Promise<void> {
  const mine = ++picks;
  activations += 1;
  try {
    const dto = projectId
      ? await api.post<ProjectsDTO>(`/projects/${projectId}/activate`, {})
      : await api.post<ProjectsDTO>("/projects/deactivate", {});
    if (mine !== picks) return;
    adopt(dto);
    store.setTick((n) => n + 1);
  } catch (err) {
    clearing = null;
    if (mine === picks) throw err;
  } finally {
    activations -= 1;
  }
}

/** All projects: a way of asking, held here and in the saved header. The stored selection
 *  stays put underneath it. */
export function setUnscoped(on: boolean): void {
  store.setUnscoped(on);
  setProjectScope(on ? ALL_PROJECTS : store.activeId());
}

/** Bring a project into the rail's scope without taking anything out of it: from "Unfiled
 *  only" it is activated, which adds it to the unfiled, and over another project the scope
 *  widens to all of them. */
export async function showProject(projectId: string): Promise<void> {
  const active = activeProjectId();
  if (store.unscoped() || active === projectId) return;
  if (active === null) await setActiveProject(projectId);
  else setUnscoped(true);
}

export async function createProject(
  name: string,
  rootPath: string,
): Promise<Project> {
  const created = await api.post<Project>("/projects", { name, rootPath });
  refreshProjects();
  return created;
}

/** The project for a folder, filed on first use. The backend matches on the resolved path,
 *  so the same folder twice is the same project. */
export async function ensureProjectForPath(rootPath: string): Promise<Project> {
  const project = await api.post<Project>("/projects/ensure", { rootPath });
  refreshProjects();
  return project;
}

export async function updateProject(
  id: string,
  patch: { name?: string; baseRef?: string; archived?: boolean },
): Promise<Project> {
  const updated = await api.patch<Project>(`/projects/${id}`, patch);
  refreshProjects();
  return updated;
}

/**
 * Hides a project and clears it from the selection.
 *
 * @returns Undoes both. The selection comes back only if nothing has been picked since.
 */
export async function archiveProject(id: string): Promise<() => Promise<void>> {
  const wasSelected = store.activeId() === id;
  await updateProject(id, { archived: true });
  if (wasSelected) await select(null).catch(() => undefined);
  const after = picks;
  return async () => {
    await updateProject(id, { archived: false });
    if (wasSelected && picks === after) await select(id);
  };
}

export async function deleteProject(id: string): Promise<void> {
  await api.del(`/projects/${id}`);
  // Deleting the active project clears the selection backend-side, so read it back.
  const dto = await fetchProjects();
  adopt(dto);
  refreshProjects();
}
