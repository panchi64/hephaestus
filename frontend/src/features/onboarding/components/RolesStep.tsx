import type { JSX } from "@solidjs/web";
import {
  encodeModelValue,
  modelGroups,
  type ModelSelection,
} from "~/lib/stores/models";
import {
  useModelAssignments,
  type AssignableRole,
} from "~/features/settings/useModelAssignments";
import { modelReason, rolesBriefing } from "../briefings";
import {
  chatChoices,
  embeddingChoices,
  scannedModel,
  type LocalServer,
} from "../model";
import { ChoiceRow, DEFAULT_PICK, type RowOption } from "./ChoiceRow";
import { StepShell } from "./StepShell";

/** Roles: background, and search & memory, one line each with a dropdown on
 *  its current pick. Nothing is bound here unless the operator picks it. */
export function RolesStep(props: {
  servers: LocalServer[];
  onBack: () => void;
  onContinue: () => void;
}): JSX.Element {
  const a = useModelAssignments();
  const endpoints = () => a.endpoints() ?? [];

  const scanned = (sel: ModelSelection) => {
    const ep = endpoints().find((e) => e.id === sel.endpointId);
    return ep ? scannedModel(props.servers, ep.baseUrl, sel.model) : undefined;
  };
  const endpointName = (sel: ModelSelection) =>
    endpoints().find((e) => e.id === sel.endpointId)?.name ?? "";

  const toOptions = (
    list: ModelSelection[],
    reason: (sel: ModelSelection) => string,
    recommend?: (sel: ModelSelection) => boolean,
  ): RowOption[] =>
    list.map((sel) => ({
      id: encodeModelValue(sel),
      title: sel.model,
      reason: reason(sel),
      hint: [recommend?.(sel) ? "Recommended" : "", endpointName(sel)]
        .filter(Boolean)
        .join(" · "),
    }));

  const chatModels = () =>
    chatChoices(modelGroups(), endpoints(), props.servers);
  const embedders = () =>
    embeddingChoices(modelGroups(), endpoints(), props.servers);
  const scannedEmbedder = () =>
    embedders().find((sel) => scanned(sel)?.kind === "embeddings");

  const current = (role: AssignableRole): string =>
    a.roleValue(role) || DEFAULT_PICK;

  const pick =
    (role: AssignableRole) =>
    (id: string): Promise<void> =>
      id === DEFAULT_PICK ? a.clearRole(role) : a.bindPicked(role, id);

  const briefing = (): string => {
    const found = scannedEmbedder();
    const server = found
      ? endpoints().find((e) => e.id === found.endpointId)?.name
      : undefined;
    return rolesBriefing(
      found && server ? { server, model: found.model } : undefined,
    );
  };

  const recallPurpose = (): string => {
    const found = scannedEmbedder();
    return found && current("embedding") === DEFAULT_PICK
      ? `Recall across past threads · ${found.model} available`
      : "Recall across past threads and memories.";
  };

  return (
    <StepShell
      briefing={briefing()}
      title="Other models"
      aside="Optional"
      buttons={[
        { label: "Back", onClick: props.onBack },
        {
          label: "Continue",
          kbd: "↵",
          primary: true,
          onClick: props.onContinue,
        },
      ]}
    >
      <div class="divide-y divide-line">
        <ChoiceRow
          label="Background model"
          purpose="Titles, summaries, and checks on replies."
          defaultTitle="Same as chat model"
          defaultMeaning="No extra model; background work shares the chat model."
          value={current("utility")}
          options={toOptions(chatModels(), (sel) => modelReason(scanned(sel)))}
          onPick={pick("utility")}
        />
        <ChoiceRow
          label="Search & memory model"
          purpose={recallPurpose()}
          defaultTitle="Keyword recall"
          defaultMeaning="Recall matches words, not meaning. Picking a model re-indexes."
          value={current("embedding")}
          options={toOptions(
            embedders(),
            (sel) =>
              scanned(sel)?.kind === "embeddings"
                ? "An embedding model: recall by meaning."
                : "Must be an embedding model.",
            (sel) => scanned(sel)?.kind === "embeddings",
          )}
          onPick={pick("embedding")}
        />
      </div>
    </StepShell>
  );
}
