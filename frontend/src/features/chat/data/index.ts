/** The chat seam: everything outside this folder reaches the backend, and opens threads,
 *  through here. */

export { CONTINUE_PROMPT } from "./constants";

export {
  isPinned,
  orderSessions,
  pinnedIds,
  refreshSessions,
  togglePin,
  useChatSessions,
  useChatSessionsError,
  useChatSessionsFailed,
  useSessionArrivals,
} from "./sessions";

export { useSessionsFreshness } from "./sessionsFreshness";

export { setWorkspaceOpen, workspaceOpen } from "./workspaceCollapse";

export { REVEAL_SPEED_MS, titleReveals } from "./titleReveals";

export type { FirstMessage } from "./entry";

export { formatArgs } from "./messages";

export {
  conversationGrantsRevision,
  deleteConversation,
  dropGoneDrafts,
  fetchAutoCompactOverride,
  fetchGrants,
  fetchPlan,
  forkConversation,
  regenerateTitle,
  renameConversation,
  revokeGrant,
  setAutoCompactOverride,
  setConversationPrivate,
  useChatSession,
} from "./conversations";

export {
  closeBrowser,
  createBrowserInput,
  fetchBrowserSession,
  openBrowser,
  streamBrowserView,
  type BrowserFrame,
  type BrowserSession,
  type BrowserViewEnd,
  type BrowserViewEvent,
} from "./browser";

export type { BrowserInput } from "./browserInput";

export {
  discardBranch,
  fetchBranch,
  mergeBranch,
  type BranchState,
  type FileChange,
} from "./branch";

export {
  fetchChangeDiff,
  fetchChanges,
  pendingCount,
  revertChanges,
  type ChangedFile,
  type ProjectChanges,
  type RevertReport,
  type ThreadChanges,
} from "./changes";

export {
  fetchAgentChanges,
  fetchOwnCallsign,
  fetchSubagents,
  isLive,
  modelText,
  openSubagentThread,
  stopSubagent,
  subagentName,
  subagentShortName,
  type ReportFindings,
  type ReportSource,
  type Subagent,
  type SubagentModelSource,
  type SubagentsRead,
  type SubagentStatus,
} from "./subagents";

export {
  fetchSnapshotDiffs,
  fetchSnapshotFiles,
  fetchSnapshotFileText,
  snapshotFilePath,
} from "./snapshots";

export { createChatStream, type ChatStreamOptions } from "../stream/chatStream";

export { mainChat, type MainChat } from "../mainChat";

export {
  closeThread,
  newThread,
  openThread,
  openThreadId,
  type NewThreadOptions,
} from "../threadNavigation";
