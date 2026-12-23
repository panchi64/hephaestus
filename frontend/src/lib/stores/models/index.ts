/** Global model state, shared by every surface: one read each of endpoints, providers
 *  and role bindings. Role writes go through these actions, never a feature-local PUT.
 *  The chat model is the backend's `main` role binding, so server-initiated work runs on
 *  the model the operator picked. */

export {
  setEndpointEnabled,
  setRoleBinding,
  setSelectedModel,
  testEndpoint,
  type EndpointTestResult,
} from "./actions";
export {
  endpointById,
  endpointsLanded,
  endpointsListing,
  providerById,
  providersListing,
  refreshEndpoints,
  useEndpoints,
  useProviders,
} from "./catalog";
export {
  endpointDiscovery,
  modelGroups,
  modelsRefreshing,
  refreshModels,
  type DiscoveryStatus,
  type EndpointDiscovery,
  type ModelChoice,
  type ModelGroup,
} from "./discovery";
export {
  effectiveContextWindow,
  effectiveEndpoint,
  effectiveSelection,
  effectiveUsesEffort,
  effectiveValue,
  modelPickerGroups,
  selectedModelLabel,
  sendBlockedReason,
} from "./picker";
export { refreshRoles, rolesLanded, rolesListing, useRoles } from "./roles";
export {
  decodeModelValue,
  encodeModelValue,
  sameSelection,
  type ModelSelection,
} from "./selection";
export {
  fetchRoles,
  type ModelEndpoint,
  type ModelProvider,
  type RoleBinding,
  type RoleBindings,
} from "./wire";
