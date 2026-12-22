import { errorText, toast } from "~/ui";
import {
  decodeModelValue,
  effectiveSelection,
  encodeModelValue,
  endpointsListing,
  refreshEndpoints,
  refreshModels,
  rolesListing,
  type ModelEndpoint,
  type ModelSelection,
} from "~/lib/stores/models";
import { setRoleBinding, setSelectedModel } from "./data";
import { MODEL_ROLE_NAMES } from "./model";

/** The jobs a model can be given, by the backend's role id. */
export type AssignableRole = "main" | "utility" | "subagent" | "embedding";

/** The roles an empty binding is a default for rather than a gap: background work runs on
 *  the chat model, and a sub-agent on the model of whoever launched it. */
export type InheritingRole = "utility" | "subagent";

/** The empty binding, which is how "same as chat model" and "same as parent" are
 *  spelled. */
export const SAME_AS_CHAT = "";

/** Reads and writes for "which model does what", shared by Settings → Models and the
 *  first-run walkthrough. Every write goes through the store's role actions, and the chat
 *  pick through the same action the composer's picker uses, so no surface can disagree. */
export function useModelAssignments() {
  const endpoints = endpointsListing;
  const roles = rolesListing;

  const endpointById = (id: string | undefined): ModelEndpoint | undefined =>
    id ? (endpoints() ?? []).find((e) => e.id === id) : undefined;

  /** Re-ask the endpoints what they serve whenever a picker opens: a model loaded since
   *  the page did is otherwise invisible, since no endpoint row changes when it appears. */
  const rediscover = (): void => {
    refreshEndpoints();
    refreshModels();
  };

  const chatEndpoint = (): ModelEndpoint | undefined =>
    endpointById(effectiveSelection()?.endpointId);

  const pickChat = async (sel: ModelSelection): Promise<boolean> => {
    try {
      await setSelectedModel(sel);
      return true;
    } catch (e) {
      toast.error(`Couldn't set the chat model. ${errorText(e)}`);
      return false;
    }
  };

  const roleEndpoint = (role: AssignableRole): ModelEndpoint | undefined =>
    endpointById(roles()?.[role]?.endpointIds?.[0]);

  /** The role's chain with `head` promoted to primary and every other member kept behind
   *  it: picking a model must not silently drop the fallbacks configured on the ENDPOINTS
   *  tab (the invariant `FallbackChainsSection` holds when reordering). */
  const chainHeadedBy = (role: AssignableRole, head: string): string[] => [
    head,
    ...(roles()?.[role]?.endpointIds ?? []).filter((id) => id !== head),
  ];

  /** A role's pick as one picker value: the pinned model, else the head endpoint's own
   *  default — what the backend resolves to. Picking always pins explicitly. */
  const roleValue = (role: AssignableRole): string => {
    const ep = roleEndpoint(role);
    if (!ep) return "";
    const model = roles()?.[role]?.model ?? ep.model;
    return model ? encodeModelValue({ endpointId: ep.id, model }) : "";
  };

  /** Binds `role` to a chain and model; an empty chain is its default. */
  const bind = async (
    role: AssignableRole,
    chain: string[],
    model: string | null,
  ): Promise<void> => {
    try {
      if (await setRoleBinding(role, chain, model))
        toast.info("Re-embedding memories and threads for the new model…");
    } catch (e) {
      const name = MODEL_ROLE_NAMES[role].toLowerCase();
      toast.error(`Couldn't set the ${name}. ${errorText(e)}`);
    }
  };

  /** Binds `role` to the picked endpoint and model. */
  const bindPicked = async (
    role: AssignableRole,
    value: string,
  ): Promise<void> => {
    const sel = decodeModelValue(value);
    if (sel) await bind(role, chainHeadedBy(role, sel.endpointId), sel.model);
  };

  /** Unbinds `role`, back to its default: background work on the chat model, keyword
   *  recall. */
  const clearRole = (role: AssignableRole): Promise<void> =>
    bind(role, [], null);

  /** Binds `role` to the pick, or unbinds it back to its default for the empty value. */
  const pickOrInherit = (role: InheritingRole, value: string): Promise<void> =>
    value === SAME_AS_CHAT ? clearRole(role) : bindPicked(role, value);

  return {
    endpoints,
    roles,
    rediscover,
    chatEndpoint,
    pickChat,
    roleEndpoint,
    roleValue,
    pickOrInherit,
    bindPicked,
    clearRole,
  };
}
