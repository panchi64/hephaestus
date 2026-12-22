import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Panel,
  Row,
  Stack,
  StatusDot,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { changeRoleBinding } from "../data";
import {
  BINDABLE_ROLES,
  MODEL_ROLE_NAMES,
  moved,
  withRestored,
} from "../model";
import { healthStatus } from "./EndpointHealthFlag";
import {
  endpointsListing,
  rolesListing,
  type ModelEndpoint,
} from "~/lib/stores/models";

type ChainRole = (typeof BINDABLE_ROLES)[number];

/** Each bindable role's ordered fallback chain (first = primary). Which model a job uses
 *  is picked on its card; this decides where the request goes when the primary is down. */
export function FallbackChainsSection(): JSX.Element {
  const endpoints = endpointsListing;
  const roles = rolesListing;

  const chainFor = (role: ChainRole): string[] =>
    roles()?.[role]?.endpointIds ?? [];
  const endpointById = (id: string): ModelEndpoint | undefined =>
    (endpoints() ?? []).find((e) => e.id === id);
  const endpointName = (id: string): string => endpointById(id)?.name ?? id;
  // A disabled endpoint reads as dead, since the chain switches past it.
  const chainHealth = (id: string): "nominal" | "alert" | "idle" => {
    const ep = endpointById(id);
    if (!ep || !ep.enabled) return "alert";
    return healthStatus(ep.lastStatus);
  };
  const unboundFor = (role: ChainRole): ModelEndpoint[] => {
    const bound = new Set(chainFor(role));
    return (endpoints() ?? []).filter((e) => !bound.has(e.id));
  };

  // Re-binding keeps the pinned model: reordering must not change which model answers.
  const applyChain = async (
    role: ChainRole,
    edit: (chain: string[]) => string[],
  ): Promise<boolean> => {
    try {
      const reembeds = await changeRoleBinding(role, (bound) => ({
        ...bound,
        endpointIds: edit(bound.endpointIds),
      }));
      if (reembeds)
        toast.info("Re-embedding memories and threads for the new model…");
      return true;
    } catch (e) {
      const name = MODEL_ROLE_NAMES[role].toLowerCase();
      toast.error(`Couldn't update the ${name} chain. ${errorText(e)}`);
      return false;
    }
  };
  const addToRole = (role: ChainRole, id: string) =>
    applyChain(role, (chain) => (chain.includes(id) ? chain : [...chain, id]));
  const removeFromRole = async (role: ChainRole, id: string): Promise<void> => {
    const name = endpointName(id);
    let at = 0;
    const removed = await applyChain(role, (chain) => {
      at = chain.indexOf(id);
      return chain.filter((x) => x !== id);
    });
    if (!removed || at < 0) return;
    toast.success(`Removed ${name}.`, {
      action: {
        label: "Undo",
        onClick: () =>
          void applyChain(role, (chain) =>
            withRestored(chain, id, at, (each) => each),
          ),
        outlivesLock: true,
      },
    });
  };
  const moveInRole = (role: ChainRole, id: string, by: -1 | 1) =>
    applyChain(role, (chain) => moved(chain, id, by));

  return (
    <Show when={endpoints() && roles()}>
      <Panel label="Fallback chains">
        <Stack gap={4}>
          <Text variant="caption" tone="dim">
            Where a request goes when the primary endpoint is down. The
            background, sub-agent and search &amp; memory models each have an
            ordered chain (first = primary) that skips dead or disabled
            endpoints. Chat model has one endpoint and no chain.
          </Text>
          <Show
            when={(endpoints() ?? []).length}
            fallback={
              <Text variant="caption" tone="dim">
                Add an endpoint to build a chain.
              </Text>
            }
          >
            <For each={BINDABLE_ROLES}>
              {(role) => (
                <Stack gap={2}>
                  <Text variant="label" tone="bright">
                    {MODEL_ROLE_NAMES[role]}
                  </Text>
                  <Show
                    when={chainFor(role).length}
                    fallback={
                      <Text variant="caption" tone="dim">
                        No endpoints in this chain. Add one below.
                      </Text>
                    }
                  >
                    <Stack gap={0}>
                      <For each={chainFor(role)}>
                        {(id, i) => (
                          <Row
                            align="center"
                            justify="between"
                            gap={2}
                            class="py-1.5"
                          >
                            <Row gap={2} align="center" class="min-w-0">
                              <Text variant="micro" tone="dim">
                                {i() + 1}
                              </Text>
                              <StatusDot status={chainHealth(id)} />
                              <Text
                                variant="label"
                                tone="default"
                                truncate
                                class="min-w-0"
                              >
                                {endpointName(id)}
                              </Text>
                              <Show when={i() === 0}>
                                <StatusFlag status="nominal">
                                  Primary
                                </StatusFlag>
                              </Show>
                            </Row>
                            <span class="flex shrink-0 items-center gap-1">
                              <Button
                                variant="ghost"
                                size="sm"
                                leading="chevron-up"
                                aria-label="Move earlier in the chain"
                                disabled={i() === 0}
                                onClick={() => void moveInRole(role, id, -1)}
                              />
                              <Button
                                variant="ghost"
                                size="sm"
                                leading="chevron-down"
                                aria-label="Move later in the chain"
                                disabled={i() === chainFor(role).length - 1}
                                onClick={() => void moveInRole(role, id, 1)}
                              />
                              <Button
                                variant="ghost"
                                size="sm"
                                leading="close"
                                aria-label="Remove from the chain"
                                onClick={() => void removeFromRole(role, id)}
                              />
                            </span>
                          </Row>
                        )}
                      </For>
                    </Stack>
                  </Show>
                  <Show when={unboundFor(role).length}>
                    <div class="flex flex-wrap gap-2">
                      <For each={unboundFor(role)}>
                        {(ep) => (
                          <Button
                            variant="ghost"
                            size="sm"
                            leading="plus"
                            onClick={() => void addToRole(role, ep.id)}
                          >
                            {ep.name}
                          </Button>
                        )}
                      </For>
                    </div>
                  </Show>
                </Stack>
              )}
            </For>
          </Show>
        </Stack>
      </Panel>
    </Show>
  );
}
