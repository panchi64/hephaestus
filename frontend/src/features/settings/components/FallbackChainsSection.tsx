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
import { setRoleBinding } from "../data";
import { BINDABLE_ROLES, MODEL_ROLE_NAMES } from "../model";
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
  const modelFor = (role: ChainRole): string | null =>
    roles()?.[role]?.model ?? null;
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
  const applyChain = async (role: ChainRole, next: string[]) => {
    try {
      if (await setRoleBinding(role, next, modelFor(role)))
        toast.info("Re-embedding memories and threads for the new model…");
    } catch (e) {
      const name = MODEL_ROLE_NAMES[role].toLowerCase();
      toast.error(`Couldn't update the ${name} chain. ${errorText(e)}`);
    }
  };
  const addToRole = (role: ChainRole, id: string) =>
    applyChain(role, [...chainFor(role), id]);
  const removeFromRole = (role: ChainRole, id: string) =>
    applyChain(
      role,
      chainFor(role).filter((x) => x !== id),
    );
  const moveInRole = (role: ChainRole, index: number, dir: -1 | 1) => {
    const chain = [...chainFor(role)];
    const j = index + dir;
    if (j < 0 || j >= chain.length) return;
    [chain[index], chain[j]] = [chain[j], chain[index]];
    return applyChain(role, chain);
  };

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
                                onClick={() => void moveInRole(role, i(), -1)}
                              />
                              <Button
                                variant="ghost"
                                size="sm"
                                leading="chevron-down"
                                aria-label="Move later in the chain"
                                disabled={i() === chainFor(role).length - 1}
                                onClick={() => void moveInRole(role, i(), 1)}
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
