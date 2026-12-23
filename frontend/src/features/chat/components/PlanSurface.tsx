import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Markdown, Text } from "~/ui";
import type { PlanDocument, PlanStatus } from "../model";
import { SurfaceBody, SurfaceSection } from "./surfaceChrome";

/** How each state reads, and how loudly. `pending` is the only one that is a question;
 *  the rest are a record of one already answered, and record-shaped states stay quiet. */
const STATUS: Record<
  PlanStatus,
  { label: string; tone: "warn" | "nominal" | "alert" | "idle" }
> = {
  pending: { label: "Awaiting your approval", tone: "warn" },
  approved: { label: "Approved", tone: "nominal" },
  revising: { label: "Revising", tone: "idle" },
  denied: { label: "Rejected", tone: "alert" },
};

/** The status as this build can word it. A backend that adds a fifth reads as a plain
 *  state name rather than throwing on the lookup — the document beneath it is the point
 *  of the panel, and losing all of it to an unrecognised flag would be the wrong trade.
 *
 *  Exported for the pane header, which is where the status is printed: it is a fact
 *  about the pane, like every other surface's meta, not a line of the document. */
export const planStatusOf = (status: PlanStatus): (typeof STATUS)[PlanStatus] =>
  STATUS[status] ?? { label: String(status).toUpperCase(), tone: "idle" };

/** The plan the agent wants to carry out, to be read before it is answered. The answer is
 *  given in `ParkDock` with every other approval; its status is on the pane's bar. */
export function PlanSurface(props: {
  plan: () => PlanDocument | null;
  speaker: string;
}): JSX.Element {
  return (
    <SurfaceBody>
      <Show
        when={props.plan()}
        keyed
        fallback={
          <EmptyState
            icon="route"
            message="No plan yet"
            hint={`At the Plan only level, the plan ${props.speaker} proposes appears here for you to read before approving.`}
          />
        }
      >
        {(plan) => (
          <div class="flex max-w-prose flex-col gap-3">
            <div class="flex flex-col gap-1">
              <Text variant="readout" tone="bright">
                {plan.title}
              </Text>
              {/* The one status that is a wait rather than a record. Written out, because
                  the gap between asking for changes and the next draft is a whole model
                  turn and silence over it reads as something having gone wrong. */}
              <Show when={plan.status === "revising"}>
                <Text variant="caption" tone="dim">
                  {props.speaker} is writing the next draft. You will be asked
                  again when it is ready.
                </Text>
              </Show>
            </div>

            <Markdown dense>{plan.body}</Markdown>

            <Show when={plan.steps.length > 0}>
              <SurfaceSection label="Steps" count={plan.steps.length}>
                {/* Numbered, because the order is part of what is being agreed — and
                    because on approval these become the thread's task list in exactly
                    this order. */}
                <ol class="flex list-decimal flex-col gap-1 pl-5">
                  <For each={plan.steps}>
                    {(step) => (
                      <li>
                        <Text variant="body">{step}</Text>
                      </li>
                    )}
                  </For>
                </ol>
              </SurfaceSection>
            </Show>
          </div>
        )}
      </Show>
    </SurfaceBody>
  );
}
