import { createContext, useContext } from "solid-js";
import { subagentName, type Subagent } from "./data/subagents";

/** The thread's sub-agents, for a row that names one: who it is, how to open it, and
 *  where its report landed. Every row reads the one roster the room already polls. */
export interface AgentDirectory {
  /** By handle, which is unique within a thread's tree. */
  find: (handle: string | undefined) => Subagent | undefined;
  /** What the agent that launched this one is called. */
  parentName: (agent: Subagent) => string;
  /** Put its view on screen. */
  open: (agent: Subagent) => void;
  /** The transcript row its newest report is in. */
  reportOf: (handle: string) => string | undefined;
  scrollTo: (messageId: string) => void;
}

/** Null in a view with no roster, such as a compare pane. */
export const AgentDirectoryContext = createContext<AgentDirectory | null>(null);

export const useAgentDirectory = (): AgentDirectory | null =>
  useContext(AgentDirectoryContext);

/** The full name behind a handle, or undefined for one the roster doesn't hold. */
export function useAgentName(): (
  handle: string | null | undefined,
) => string | undefined {
  const directory = useAgentDirectory();
  return (handle) => {
    const who = directory?.find(handle ?? undefined);
    return who && subagentName(who);
  };
}
