/** Every model write the app makes, each followed by the re-read that reconciles it. */

import { api } from "~/lib/api";
import type {
  EndpointErrorCategory,
  EndpointTestDTO,
} from "~/lib/api/models-types";
import { refreshEndpoints } from "./catalog";
import { echoSelection, selectedModel } from "./picker";
import { refreshRoles } from "./roles";
import { sameSelection, type ModelSelection } from "./selection";

/** The result of probing one endpoint (also persisted server-side). */
export interface EndpointTestResult {
  status: "ok" | "error";
  errorCategory: EndpointErrorCategory;
  errorDetail: string;
  checkedAt: string;
}

async function putRoleBinding(
  role: string,
  endpointIds: string[],
  model: string | null,
): Promise<void> {
  await api.put(`/models/roles/${role}`, {
    endpoint_ids: endpointIds,
    model,
  });
}

/** Bind a role to an ordered endpoint chain (plus an optional pinned model). A refused
 *  bind throws the backend's plain-language 422 for the caller to show. */
export async function setRoleBinding(
  role: string,
  endpointIds: string[],
  model: string | null = null,
): Promise<void> {
  try {
    await putRoleBinding(role, endpointIds, model);
  } finally {
    refreshRoles();
  }
}

/** Persist the chat model as the `main` binding, moving the echo optimistically and
 *  rolling it back if the write fails. A null pick is a no-op. */
export async function setSelectedModel(
  sel: ModelSelection | null,
): Promise<void> {
  if (!sel) return;
  const previous = selectedModel();
  echoSelection(sel);
  try {
    await putRoleBinding("main", [sel.endpointId], sel.model);
    refreshRoles();
  } catch (e) {
    // Roll back only while the echo still shows this pick: a later one may already be
    // persisted, and the re-read confirms it.
    if (sameSelection(selectedModel(), sel)) echoSelection(previous);
    refreshRoles();
    throw e;
  }
}

/** Probe an endpoint now; the backend persists the verdict, so the catalog is re-read. */
export async function testEndpoint(id: string): Promise<EndpointTestResult> {
  const dto = await api.post<EndpointTestDTO>(
    `/models/endpoints/${id}/test`,
    {},
  );
  refreshEndpoints();
  return {
    status: dto.status,
    errorCategory: dto.error_category,
    errorDetail: dto.error_detail,
    checkedAt: dto.checked_at,
  };
}

/** Enable or disable an endpoint; the picker excludes disabled ones. */
export async function setEndpointEnabled(
  id: string,
  enabled: boolean,
): Promise<void> {
  await api.patch(`/models/endpoints/${id}`, { enabled });
  refreshEndpoints();
}
