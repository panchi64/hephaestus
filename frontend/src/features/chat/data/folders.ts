import { api } from "~/lib/api";
import type { StagedFolder } from "~/lib/stores/stagedFolders";

export interface ThreadFolder {
  projectId: string;
  path: string;
  name: string;
  writable: boolean;
}

export interface ThreadFolderList {
  folders: ThreadFolder[];
  /** False when a folder the thread already had covers the one asked for. */
  changed: boolean;
}

const url = (conversationId: string, projectId = "", stop = false): string =>
  `/operator/conversations/${conversationId}/folders${
    projectId && `/${projectId}`
  }${stop ? "?stop=true" : ""}`;

export interface CheckedFolder {
  path: string;
  name: string;
  /** Another folder the thread will have already covers it. */
  covered: boolean;
}

/** The folder a path names, for a new thread that will be given those `beside` it and be filed
 *  under `projectId`; rejects with the reason when it can't have this one too. */
export const checkFolder = (
  path: string,
  beside: readonly StagedFolder[],
  projectId: string | undefined,
): Promise<CheckedFolder> =>
  api.post("/operator/folders/check", {
    path,
    beside: beside.map((f) => ({ path: f.path, writable: f.writable })),
    projectId,
  });

export const fetchFolders = (
  conversationId: string,
): Promise<ThreadFolderList> => api.get(url(conversationId));

export const addFolder = (
  conversationId: string,
  path: string,
): Promise<ThreadFolderList> => api.post(url(conversationId), { path });

/** `stop` ends the thread's run and its agents first, which taking access away needs. */
export const setFolderAccess = (
  conversationId: string,
  projectId: string,
  writable: boolean,
  stop: boolean,
): Promise<ThreadFolderList> =>
  api.patch(url(conversationId, projectId, stop), { writable });

export const removeFolder = (
  conversationId: string,
  projectId: string,
  stop: boolean,
): Promise<ThreadFolderList> =>
  api.del<ThreadFolderList>(url(conversationId, projectId, stop));
