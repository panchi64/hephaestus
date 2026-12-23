import { createMemo, createSignal, For, onCleanup, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Composer, cx, MetClock, Tabs, Text, type TabItem } from "~/ui";
import { AllowHostContext, type AllowHost } from "../allowHostContext";
import {
  isLive,
  modelText,
  subagentName,
  subagentShortName,
  type Subagent,
} from "../data";
import { allowDomain } from "../data/egress";
import { provideComposer, returnDraft } from "../returnedDrafts";
import { createStickToBottom } from "../stickToBottom";
import { asksOperator, fullness, stateSpec } from "../subagentRoster";
import { useSubagentTranscript } from "../subagentTranscript";
import { agentDraftKey } from "../threadDrafts";
import { taskSummary, tasksAt } from "../taskItems";
import { withdrawQueued } from "../withdrawQueued";
import { AgentAsk } from "./AgentAskDock";
import { InboxRows } from "./InboxRows";
import { SubagentChanges, SubagentReports } from "./SubagentSections";
import { SubagentTranscript } from "./SubagentTranscript";
import { TaskRows } from "./TaskRows";

type Section = "transcript" | "brief" | "tasks" | "report" | "changes";

/**
 * One sub-agent: what it was asked, what it is doing, what came of it, and a line to it.
 *
 * What it asks of the operator and the message box stay at the foot whichever section is
 * open, so answering never means finding the right one first.
 */
export function SubagentDetail(props: {
  agent: Subagent;
  /** Every sub-agent of the thread, for going from one to the next. */
  roster: Subagent[];
  /** What the agent that launched one of them is called. */
  parentOf: (agent: Subagent) => string;
  /** Whether this view is showing. Its ask is drawn over the chat's composer otherwise. */
  onScreen: boolean;
  fontStep: number;
  softWrap: boolean;
  onSelect: (id: string | null) => void;
  onStop: () => void;
  onOpenThread: () => void;
  onChanged: () => void;
}): JSX.Element {
  const agent = () => props.agent;
  const parent = (): string => props.parentOf(agent());
  const transcript = useSubagentTranscript(agent, () => props.onChanged());
  const { stream } = transcript;
  const draftKey = (): string => agentDraftKey(agent().conversationId);
  onCleanup(
    provideComposer({
      key: draftKey,
      receive: (text) => stream.stashDraft(text),
    }),
  );
  /** Gives text back to this agent's draft, whether or not its panel is still up. */
  const returnTo = (): ((text: string) => void) => {
    const initialKey = draftKey();
    return (text) => returnDraft(initialKey, text);
  };
  const state = () => stateSpec(agent(), parent());
  const [section, setSection] = createSignal<Section>("transcript");

  const sections = createMemo<TabItem[]>(() => {
    const { tasks, summary, findings, earlierReports, branch, endedAt } =
      agent();
    const { done, total } = taskSummary(tasks);
    return [
      { value: "transcript", label: "Transcript" },
      { value: "brief", label: "Brief" },
      ...(total > 0
        ? [{ value: "tasks", label: `Tasks ${done}/${total}` }]
        : []),
      ...((endedAt && summary) || findings || earlierReports.length > 0
        ? [{ value: "report", label: "Report" }]
        : []),
      ...(branch ? [{ value: "changes", label: "Changes" }] : []),
    ];
  });
  const shown = (): Section =>
    sections().some((item) => item.value === section())
      ? section()
      : "transcript";

  const facts = () =>
    [
      agent().agentClass,
      agent().name,
      modelText(agent()),
      fullness(agent()) !== null && `context ${fullness(agent())}%`,
    ]
      .filter(Boolean)
      .join(" · ");

  const allowHost: AllowHost = async (host) => {
    await allowDomain(agent().conversationId, host);
  };

  const send = (text: string): Promise<boolean> => {
    setSection("transcript");
    return stream.send(text, []);
  };

  return (
    <div class="flex h-full min-h-0 flex-col">
      <nav
        aria-label="Sub-agents"
        class="scrollbar-thin flex shrink-0 items-center gap-1 overflow-x-auto px-2 pt-1"
      >
        <Button
          variant="ghost"
          size="sm"
          leading="chevron-left"
          onClick={() => props.onSelect(null)}
        >
          All
        </Button>
        <For each={props.roster} keyed={(each) => each.id}>
          {(each) => (
            <button
              type="button"
              title={subagentName(each())}
              aria-label={`${subagentName(each())}, ${stateSpec(each(), props.parentOf(each())).word}`}
              aria-current={each().id === agent().id ? "true" : undefined}
              onClick={() => props.onSelect(each().id)}
              class={cx(
                "flex shrink-0 items-center gap-1.5 px-2 py-1",
                each().id === agent().id
                  ? "heph-selected-edge-b bg-raised"
                  : "hover:bg-raised",
              )}
            >
              <span
                aria-hidden="true"
                class={cx("size-2 shrink-0", stateSpec(each()).glyph)}
              />
              <Text
                variant="micro"
                tone={each().id === agent().id ? "bright" : "dim"}
              >
                {subagentShortName(each())}
              </Text>
            </button>
          )}
        </For>
      </nav>

      <header class="flex shrink-0 flex-col gap-0.5 px-3 pt-2 pb-1">
        <div class="flex items-center gap-2">
          <Text variant="body" tone="bright" class="min-w-0 truncate">
            {subagentName(agent())}
          </Text>
          <span class="ml-auto flex shrink-0 items-center gap-1">
            <Show when={isLive(agent())}>
              <Button
                variant="ghost"
                size="sm"
                leading="stop"
                onClick={() => props.onStop()}
              >
                Stop
              </Button>
            </Show>
            <Button
              variant="ghost"
              size="sm"
              leading="chat"
              onClick={() => props.onOpenThread()}
            >
              {agent().opened ? "Go to thread" : "Open as thread"}
            </Button>
          </span>
        </div>
        <div class="flex items-baseline gap-2">
          <Text variant="micro" tone={state().tone}>
            {state().word}
          </Text>
          <MetClock
            startedAt={agent().startedAt}
            endedAt={agent().endedAt}
            variant="micro"
            tone="dim"
            prefix={false}
          />
        </div>
        <Text variant="micro" tone="dim" class="truncate" title={facts()}>
          {facts()}
        </Text>
      </header>

      <Tabs
        dense
        aria-label={`About ${subagentName(agent())}`}
        class="shrink-0 border-b border-line px-2 pb-1"
        items={sections()}
        value={shown()}
        onChange={(value) => setSection(value as Section)}
      />

      <Show when={shown() === "brief"}>
        <Scroll>
          <Text variant="body" class="block break-words whitespace-pre-wrap">
            {agent().task}
          </Text>
        </Scroll>
      </Show>
      <Show when={shown() === "tasks"}>
        <Scroll>
          <TaskRows items={() => tasksAt(agent().tasks, isLive(agent()))} all />
        </Scroll>
      </Show>
      <Show when={shown() === "report"}>
        <Scroll>
          <SubagentReports agent={agent()} />
        </Scroll>
      </Show>
      <Show when={shown() === "changes"}>
        <div class="min-h-0 flex-1">
          <SubagentChanges
            agent={agent()}
            parent={parent()}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
          />
        </div>
      </Show>
      {/* Hidden rather than unmounted, so leaving it keeps its place and its stream. */}
      <Transcript hidden={shown() !== "transcript"}>
        {/* Its commands run in its own thread, so an allowed host applies to that one. */}
        <AllowHostContext value={allowHost}>
          <SubagentTranscript transcript={transcript} />
        </AllowHostContext>
        <InboxRows
          inbox={stream.inbox()}
          onEdit={(id, text) => void stream.editQueued(id, text)}
          returnTo={returnTo}
          onWithdraw={(id) => {
            const thread = agent().conversationId;
            void withdrawQueued(id, {
              items: stream.inbox().items,
              withdraw: (each) => stream.withdrawQueued(each, thread),
              takesFiles: false,
              giveBack: returnTo(),
            });
          }}
          onHold={(id, held) => void stream.holdQueued(id, held)}
        />
      </Transcript>

      <div class="shrink-0 border-t border-line">
        <Show when={props.onScreen && asksOperator(agent())}>
          <AgentAsk
            agent={agent()}
            transcript={transcript}
            onSettled={() => props.onChanged()}
          />
        </Show>
        <div class="px-3 pt-2 pb-1">
          <Composer
            bare
            label={`Message ${subagentName(agent())}`}
            placeholder={`Message ${subagentShortName(agent())}…`}
            storageKey={draftKey()}
            prefill={stream.undeliveredDraft()}
            onPrefillConsumed={stream.clearUndeliveredDraft}
            onSend={send}
          />
        </div>
        <Text variant="caption" tone="dim" class="block px-3 pb-2">
          {parent()} hears only what {subagentShortName(agent())} reports.
        </Text>
      </div>
    </div>
  );
}

function Scroll(props: { children: JSX.Element }): JSX.Element {
  return (
    <div class="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-3 py-2">
      {props.children}
    </div>
  );
}

/** The transcript's scroller: at the end until the operator scrolls up. */
function Transcript(props: {
  hidden: boolean;
  children: JSX.Element;
}): JSX.Element {
  const follow = createStickToBottom();
  return (
    <div
      class={cx(
        "relative min-h-0 flex-1 flex-col",
        props.hidden ? "hidden" : "flex",
      )}
    >
      <div
        ref={follow.ref}
        onScroll={follow.onScroll}
        class="scrollbar-thin min-h-0 min-w-0 flex-1 overflow-y-auto px-3 py-2"
      >
        <div ref={follow.contentRef}>{props.children}</div>
      </div>
      <Show when={!follow.pinned()}>
        <Button
          variant="default"
          size="sm"
          leading="chevron-down"
          onClick={follow.jump}
          class="absolute bottom-2 left-1/2 -translate-x-1/2 bg-surface"
        >
          Jump to latest
        </Button>
      </Show>
    </div>
  );
}
