import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Disclosure, EmptyState } from "~/ui";
import { threadToast } from "../whileShown";
import { useAgentDirectory } from "../agentDirectory";
import {
  isLive,
  openSubagentThread,
  openThread,
  refreshSessions,
  stopSubagent,
  subagentShortName,
  type Subagent,
} from "../data";
import { couldnt } from "../couldnt";
import { stopThreadAgents } from "../data/subagents";
import { arrange, byLaunch, wasStopped, type Placed } from "../subagentRoster";
import type { ChatViewport } from "../useChatViewport";
import { SubagentCard } from "./SubagentCard";
import { SubagentDetail } from "./SubagentDetail";
import { SurfaceBody } from "./surfaceChrome";

/**
 * The sub-agents a thread has launched, and the view of the one that is open.
 *
 * Rows keep launch order, and only the stopped ones fold away: a finish or a failure is
 * what the operator comes here to read. The open view takes the list's place, since a live
 * transcript unfolding under its row would push the next row from under the cursor.
 */
export function SubagentsSurface(props: {
  viewport: ChatViewport;
}): JSX.Element {
  const vp = () => props.viewport;
  const directory = useAgentDirectory();
  const parentName = (agent: Subagent): string =>
    directory?.parentName(agent) ?? vp().speaker();

  const launched = createMemo(() => [...vp().subagents()].sort(byLaunch));
  // Resolved against the live list: a held card would keep the figures it was opened with.
  const open = createMemo(() =>
    vp()
      .subagents()
      .find((agent) => agent.id === vp().selectedAgent()),
  );
  const showing = createMemo(() =>
    arrange(launched().filter((s) => !wasStopped(s))),
  );
  const stopped = createMemo(() => arrange(launched().filter(wasStopped)));
  // The open one stays in its own menu if it is stopped while being read.
  const reachable = createMemo(() =>
    arrange(
      launched().filter((s) => !wasStopped(s) || s.id === vp().selectedAgent()),
    ).map((row) => row.subagent),
  );
  const live = () => vp().subagents().filter(isLive).length;

  const stop = async (agent: Subagent): Promise<void> => {
    const say = threadToast(vp().conversationId());
    try {
      await stopSubagent(agent.conversationId);
    } catch (err) {
      say.error(couldnt(`stop ${subagentShortName(agent)}`, err));
    }
    vp().refetchSubagents();
  };

  const stopAll = async (): Promise<void> => {
    const id = vp().conversationId();
    if (id === null) return;
    try {
      await stopThreadAgents(id);
    } catch (err) {
      threadToast(id).error(couldnt("stop the sub-agents", err));
    }
    vp().refetchSubagents();
  };

  const openAgentThread = async (agent: Subagent): Promise<void> => {
    if (!agent.opened) {
      const say = threadToast(vp().conversationId());
      try {
        await openSubagentThread(agent.conversationId);
      } catch (err) {
        say.error(couldnt(`open ${subagentShortName(agent)} as a thread`, err));
        return;
      }
      refreshSessions();
      vp().refetchSubagents();
    }
    openThread(agent.conversationId);
  };

  // Takes an accessor: read at the call, the whole list would be rebuilt on every poll.
  const rows = (placed: () => Placed[]): JSX.Element => (
    <ul class="flex flex-col divide-y divide-line border border-line-strong">
      {/* Keyed by id: every poll hands back new cards. */}
      <For each={placed()} keyed={({ subagent }) => subagent.id}>
        {(row) => (
          <li>
            <SubagentCard
              subagent={row().subagent}
              parent={parentName(row().subagent)}
              level={row().level}
              onOpen={() => vp().selectAgent(row().subagent.id)}
              onStop={() => void stop(row().subagent)}
            />
          </li>
        )}
      </For>
    </ul>
  );

  return (
    <Show
      when={open()}
      fallback={
        <SurfaceBody>
          <Show
            when={vp().subagents().length > 0}
            fallback={
              <EmptyState
                icon="agents"
                message="No sub-agents yet"
                hint={`When ${vp().speaker()} hands work to a sub-agent, it appears here.`}
              />
            }
          >
            {/* While the thread's own turn runs, the composer's Stop ends its agents too. */}
            <Show when={live() > 1 && !vp().sending()}>
              <div class="flex justify-end">
                <Button
                  variant="ghost"
                  size="sm"
                  leading="stop"
                  onClick={() => void stopAll()}
                >
                  Stop all
                </Button>
              </div>
            </Show>
            <Show when={showing().length > 0}>{rows(showing)}</Show>
            <Show when={stopped().length > 0}>
              <Disclosure label={`Stopped (${stopped().length})`}>
                {rows(stopped)}
              </Disclosure>
            </Show>
          </Show>
        </SurfaceBody>
      }
    >
      {/* Keyed by id, not by card: a poll must not remount the transcript, and another
          agent's must not inherit this one's. */}
      <Show when={open()?.id} keyed>
        {(id) => {
          const agent = createMemo<Subagent | undefined>(
            (prev) =>
              vp()
                .subagents()
                .find((each) => each.id === id) ?? prev,
          );
          return (
            <Show when={agent()}>
              {(shown) => (
                <SubagentDetail
                  agent={shown()}
                  roster={reachable()}
                  parentOf={parentName}
                  onScreen={vp().isOpen("agents")}
                  fontStep={vp().state().fontStep}
                  softWrap={vp().state().softWrap}
                  onSelect={vp().selectAgent}
                  onStop={() => void stop(shown())}
                  onOpenThread={() => void openAgentThread(shown())}
                  onChanged={vp().refetchSubagents}
                />
              )}
            </Show>
          );
        }}
      </Show>
    </Show>
  );
}
