import {
  createEffect,
  createMemo,
  createSignal,
  Match,
  Show,
  Switch,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import {
  ConstructionReveal,
  errorText,
  Resource,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { useModelReads } from "~/features/settings/useModelReads";
import {
  endpointsLanded,
  endpointsListing,
  modelGroups,
  refreshEndpoints,
  refreshRoles,
  rolesLanded,
  rolesListing,
} from "~/lib/stores/models";
import { completeOnboarding, useLocalServers } from "./data";
import {
  chatChoices,
  chatReady,
  endpointReady,
  preferredChoice,
  resumeStep,
  STEPS,
  stepCounter,
  stepIndex,
  workingEndpoints,
  type LocalServer,
  type StepId,
} from "./model";
import { StepSlotContext } from "./components/stepSlot";
import { ChatModelStep } from "./components/ChatModelStep";
import { TalosBriefing } from "./components/TalosBriefing";
import { EndpointStep } from "./components/EndpointStep";
import { PreparationRail, type RailEntry } from "./components/PreparationRail";
import { ReadyStep } from "./components/ReadyStep";
import { RolesStep } from "./components/RolesStep";
import { WorkspaceStep } from "./components/WorkspaceStep";

const RAIL_WIDTH = 260;

/** The first-run walkthrough: Talos's preparation checklist on the left, one step at a
 *  time in the column. Opens where the workspace stands, so a reload or a reopen from
 *  Settings resumes at the first unmet requirement. */
export function OnboardingScreen(): JSX.Element {
  const endpoints = endpointsListing;
  const roles = rolesListing;
  const reads = useModelReads();
  const scan = createSettled(useLocalServers());
  const servers = (): LocalServer[] => scan.value() ?? [];
  const scanning = (): boolean => scan.value() === undefined;
  const chatModels = createMemo(() =>
    chatChoices(modelGroups(), endpoints() ?? [], servers()),
  );
  const recommendedChat = createMemo(() =>
    preferredChoice(chatModels(), endpoints() ?? [], servers()),
  );
  const [step, setStep] = createSignal<StepId | null>(null);
  const [visited, setVisited] = createSignal<Set<StepId>>(new Set());
  const [briefing, setBriefing] = createSignal("");
  const [unsaved, setUnsaved] = createSignal(false);
  const leave = useUnsavedGuard(unsaved);

  let placed = false;
  createEffect(
    () => ({ eps: endpoints(), bindings: roles() }),
    ({ eps, bindings }) => {
      if (placed || !eps || !bindings) return;
      placed = true;
      setStep(resumeStep(eps, bindings.main));
    },
  );
  createEffect(step, (s) => {
    if (s) setVisited((v) => new Set(v).add(s));
  });

  const okEndpoints = () => workingEndpoints(endpoints() ?? []);
  const isDone = (id: StepId): boolean => {
    switch (id) {
      case "endpoint":
        return endpointReady(endpoints() ?? []);
      case "chat":
        return chatReady(roles()?.main, endpoints() ?? []);
      case "ready":
        return false;
      default:
        return visited().has(id) && stepIndex(id) < stepIndex(step() ?? id);
    }
  };
  const reachable = (id: StepId): boolean =>
    STEPS.slice(0, stepIndex(id)).every((s) => !s.required || isDone(s.id));

  const boundCount = (): number =>
    (["utility", "embedding"] as const).filter(
      (r) => (roles()?.[r]?.endpointIds.length ?? 0) > 0,
    ).length;

  const entries = (): Record<StepId, RailEntry> => ({
    endpoint: {
      done: isDone("endpoint"),
      readout: isDone("endpoint") ? `${okEndpoints().length} OK` : "REQUIRED",
    },
    chat: {
      done: isDone("chat"),
      readout: isDone("chat") ? "SET" : "REQUIRED",
    },
    roles: {
      done: isDone("roles"),
      readout: boundCount() > 0 ? `${boundCount()} SET` : "DEFAULT",
    },
    workspace: {
      done: isDone("workspace"),
      readout: isDone("workspace") ? "DONE" : "OPTIONAL",
    },
    ready: { done: false, readout: "" },
  });

  const go = (id: StepId): void => {
    if (reachable(id) && id !== step()) void leave(() => setStep(id));
  };
  const next = (): void => {
    const s = step();
    const following = s ? STEPS[stepIndex(s) + 1] : undefined;
    if (following) go(following.id);
  };
  const back = (): void => {
    const s = step();
    const previous = s ? STEPS[stepIndex(s) - 1] : undefined;
    if (previous) void leave(() => setStep(previous.id));
  };

  /** A refused finish: the read counts at the refusal, until both reads land again and
   *  say which step to reopen. */
  let resyncFrom: [number, number] | undefined;
  const enter = async (): Promise<void> => {
    try {
      await completeOnboarding();
    } catch (e) {
      toast.error(`Couldn't finish the walkthrough. ${errorText(e)}`);
      resyncFrom = [endpointsLanded(), rolesLanded()];
      refreshEndpoints();
      refreshRoles();
    }
  };
  createEffect(
    () => ({
      landed: [endpointsLanded(), rolesLanded()] as const,
      eps: endpoints(),
      bindings: roles(),
    }),
    ({ landed, eps, bindings }) => {
      if (
        !resyncFrom ||
        landed[0] <= resyncFrom[0] ||
        landed[1] <= resyncFrom[1]
      )
        return;
      resyncFrom = undefined;
      setStep(resumeStep(eps ?? [], bindings?.main));
    },
  );

  return (
    <div class="flex h-screen overflow-hidden text-text">
      <aside
        class="shrink-0 overflow-hidden max-md:hidden"
        style={{ width: `${RAIL_WIDTH}px` }}
      >
        <PreparationRail
          current={step() ?? "endpoint"}
          scanning={scanning()}
          found={servers().length}
          entries={entries()}
          reachable={reachable}
          onGo={go}
        />
      </aside>
      <main class="flex min-w-0 flex-1 justify-center overflow-y-auto px-6 py-12 max-md:px-3">
        <Show when={step() === null}>
          <Resource
            data={reads.ready}
            errorMessage="Couldn't read the models"
            onRetry={reads.retry}
          >
            {() => null}
          </Resource>
        </Show>
        <ConstructionReveal
          when={step() !== null}
          origin="top-left"
          class="my-auto h-fit w-full max-w-xl"
          contentClass="flex flex-col gap-4 p-6 max-md:p-3"
        >
          {/* The step list is hidden at this width, so the position is shown here. */}
          <Text variant="micro" tone="dim" class="font-mono md:hidden">
            {stepCounter(step() ?? "endpoint")}
          </Text>
          <TalosBriefing text={briefing()} />
          <StepSlotContext value={{ setBriefing, setUnsaved }}>
            <Show when={step()} keyed>
              {(current) => (
                <Switch>
                  <Match when={current === "endpoint"}>
                    <EndpointStep
                      servers={scan.value()}
                      scanning={scanning()}
                      onContinue={next}
                    />
                  </Match>
                  <Match when={current === "chat"}>
                    <ChatModelStep
                      servers={servers()}
                      choices={chatModels()}
                      recommended={recommendedChat()}
                      onBack={back}
                      onContinue={next}
                    />
                  </Match>
                  <Match when={current === "roles"}>
                    <RolesStep
                      servers={servers()}
                      chatModels={chatModels()}
                      onBack={back}
                      onContinue={next}
                    />
                  </Match>
                  <Match when={current === "workspace"}>
                    <WorkspaceStep onBack={back} onContinue={next} />
                  </Match>
                  <Match when={current === "ready"}>
                    <ReadyStep onEdit={go} onBack={back} onEnter={enter} />
                  </Match>
                </Switch>
              )}
            </Show>
          </StepSlotContext>
        </ConstructionReveal>
      </main>
    </div>
  );
}
