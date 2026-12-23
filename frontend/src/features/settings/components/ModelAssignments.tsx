import type { JSX } from "@solidjs/web";
import { Resource, Stack } from "~/ui";
import {
  decodeModelValue,
  effectiveValue,
  modelPickerGroups,
  sendBlockedReason,
} from "~/lib/stores/models";
import { MODEL_ROLE_NAMES } from "../model";
import {
  SAME_AS_CHAT,
  useModelAssignments,
  type AssignableRole,
} from "../useModelAssignments";
import { useModelReads } from "../useModelReads";
import { ChoosableModels } from "./ChoosableModels";
import { EmbeddingRoleControls } from "./EmbeddingRoleControls";
import { ModelRoleCard } from "./ModelRoleCard";

export function ModelAssignments(): JSX.Element {
  const reads = useModelReads();
  return (
    <Resource
      data={reads.ready}
      errorMessage="Couldn't read the models"
      onRetry={reads.retry}
    >
      {() => <RoleCards />}
    </Resource>
  );
}

/** The role cards, named by job: the model that answers you (`main`), the cheap one for
 *  background work (`utility`), the default for sub-agents (`subagent`, with the list
 *  Talos may choose from), and the one behind recall (`embedding`). */
function RoleCards(): JSX.Element {
  const a = useModelAssignments();
  const roleWindow = (role: AssignableRole): number | null =>
    a.roles()?.[role]?.contextWindow ?? null;

  const pickChat = async (value: string): Promise<void> => {
    const sel = decodeModelValue(value);
    if (sel) await a.pickChat(sel);
  };

  const withDefault = (label: string) => [
    { label: "Default", options: [{ value: SAME_AS_CHAT, label }] },
    ...modelPickerGroups(),
  ];

  return (
    <Stack gap={6}>
      <ModelRoleCard
        label={MODEL_ROLE_NAMES.main}
        description="Answers you in threads and routines."
        groups={modelPickerGroups()}
        value={effectiveValue()}
        onChange={(v) => void pickChat(v)}
        onOpen={a.rediscover}
        placeholder="No model"
        endpoint={a.chatEndpoint()}
        contextWindow={roleWindow("main")}
        implicit={a.roles()?.main?.implicit ?? false}
        warning={sendBlockedReason() ?? undefined}
      />

      <ModelRoleCard
        label={MODEL_ROLE_NAMES.utility}
        description="Titles, summaries, verification. A cheaper model is usually the right call."
        groups={withDefault("Same as chat model")}
        value={a.roleValue("utility")}
        onChange={(v) => void a.pickOrInherit("utility", v)}
        onOpen={a.rediscover}
        placeholder="Same as chat model"
        endpoint={a.roleEndpoint("utility")}
        contextWindow={roleWindow("utility")}
      />

      <ModelRoleCard
        label={MODEL_ROLE_NAMES.subagent}
        description="What a sub-agent runs on unless its Agent definition names a model of its own."
        groups={withDefault("Same as parent")}
        value={a.roleValue("subagent")}
        onChange={(v) => void a.pickOrInherit("subagent", v)}
        onOpen={a.rediscover}
        placeholder="Same as parent"
        endpoint={a.roleEndpoint("subagent")}
        contextWindow={roleWindow("subagent")}
      >
        <ChoosableModels />
      </ModelRoleCard>

      <ModelRoleCard
        label={MODEL_ROLE_NAMES.embedding}
        description="Powers recall across memories and threads. Changing this re-indexes everything."
        groups={modelPickerGroups()}
        value={a.roleValue("embedding")}
        onChange={(v) => void a.bindPicked("embedding", v)}
        onOpen={a.rediscover}
        placeholder="Not set: recall is keyword-only"
        endpoint={a.roleEndpoint("embedding")}
      >
        <EmbeddingRoleControls
          bound={a.roleEndpoint("embedding") !== undefined}
        />
      </ModelRoleCard>
    </Stack>
  );
}
