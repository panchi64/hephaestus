import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Markdown, Text } from "~/ui";
import type { PlanDocument, PlanStatus } from "../model";
import { planBody, planSections, planSteps } from "../planText";
import { PlanOutline } from "./PlanOutline";
import { SurfaceBody } from "./surfaceChrome";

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

/** A status the backend adds later reads as its name rather than throwing on the lookup. */
export const planStatusOf = (status: PlanStatus): (typeof STATUS)[PlanStatus] =>
  STATUS[status] ?? { label: String(status), tone: "idle" };

/** The plan the agent wants to carry out, to be read before it is answered. The answer is
 *  given in `ParkDock` with every other approval; its status is on the pane's bar. */
export function PlanSurface(props: {
  plan: () => PlanDocument | null;
  speaker: string;
  /** The thread's turn is running, so a next draft can be on its way. */
  live: boolean;
}): JSX.Element {
  const [scroller, setScroller] = createSignal<HTMLDivElement>();
  return (
    <SurfaceBody label={props.plan() ? "Plan" : undefined} ref={setScroller}>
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
        {(plan) => {
          const sections = createMemo(() => planSections(plan));
          return (
            <div class="flex justify-center gap-8">
              <Show when={sections().length > 0}>
                <PlanOutline
                  sections={sections()}
                  scroller={scroller}
                  class="sticky top-2 hidden w-48 shrink-0 self-start @4xl:block"
                />
              </Show>
              <article class="flex w-full max-w-160 min-w-0 flex-col gap-6">
                <Show when={plan.status === "revising"}>
                  <Text as="p" variant="body" tone="dim">
                    {props.live
                      ? `${props.speaker} is writing the next draft. You will be asked again when it is ready.`
                      : "You asked for changes. Send a message to get the next draft."}
                  </Text>
                </Show>
                <Markdown dense>{planBody(plan)}</Markdown>
                <Show when={planSteps(plan)}>
                  {(steps) => <Markdown dense>{steps()}</Markdown>}
                </Show>
              </article>
            </div>
          );
        }}
      </Show>
    </SurfaceBody>
  );
}
