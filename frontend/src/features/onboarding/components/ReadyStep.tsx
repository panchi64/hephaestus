import { createSignal, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { MetaAction, Text } from "~/ui";
import {
  effectiveSelection,
  endpointsListing,
  rolesListing,
} from "~/lib/stores/models";
import { readyBriefing } from "../briefings";
import { contextWindow } from "~/lib/format";
import { workingEndpoints, type StepId } from "../model";
import { StepShell } from "./StepShell";

interface SummaryRow {
  label: string;
  value: string;
  step: StepId;
}

/** Ready: what the workspace will run on, each line a way back to the step that set it,
 *  then the way in. */
export function ReadyStep(props: {
  onEdit: (step: StepId) => void;
  onBack: () => void;
  onEnter: () => Promise<void>;
}): JSX.Element {
  const endpoints = endpointsListing;
  const roles = rolesListing;
  const [entering, setEntering] = createSignal(false);

  const roleModel = (role: string, fallback: string): string => {
    const binding = roles()?.[role];
    if (!binding || binding.endpointIds.length === 0)
      return `Default · ${fallback}`;
    const ep = (endpoints() ?? []).find((e) => e.id === binding.endpointIds[0]);
    return binding.model ?? ep?.model ?? ep?.name ?? "Set";
  };

  const rows = (): SummaryRow[] => {
    const working = workingEndpoints(endpoints() ?? []);
    const window = roles()?.main?.contextWindow;
    return [
      {
        label: "Endpoints",
        value: working.map((e) => e.name).join(", ") || "None",
        step: "endpoint",
      },
      {
        label: "Chat model",
        value: [
          effectiveSelection()?.model ?? "None",
          window ? `${contextWindow(window)} CTX` : "",
        ]
          .filter(Boolean)
          .join(" · "),
        step: "chat",
      },
      {
        label: "Background model",
        value: roleModel("utility", "chat model"),
        step: "roles",
      },
      {
        label: "Search & memory model",
        value: roleModel("embedding", "keyword recall"),
        step: "roles",
      },
    ];
  };

  const enter = async (): Promise<void> => {
    setEntering(true);
    try {
      await props.onEnter();
    } finally {
      setEntering(false);
    }
  };

  return (
    <StepShell
      briefing={readyBriefing()}
      title="Review and enter"
      buttons={[
        { label: "Back", onClick: props.onBack },
        {
          label: entering() ? "Entering…" : "Enter workspace",
          kbd: "↵",
          primary: true,
          disabled: entering(),
          onClick: () => void enter(),
        },
      ]}
    >
      <div class="divide-y divide-line">
        <For each={rows()}>
          {(row) => (
            <div class="flex min-w-0 items-center gap-3 px-3 py-2">
              <Text variant="label" class="shrink-0">
                {row.label}
              </Text>
              <Text
                variant="micro"
                tone="bright"
                class="ml-auto min-w-0 truncate text-right font-mono uppercase"
              >
                {row.value}
              </Text>
              <MetaAction onClick={() => props.onEdit(row.step)}>
                edit
              </MetaAction>
            </div>
          )}
        </For>
      </div>
    </StepShell>
  );
}
