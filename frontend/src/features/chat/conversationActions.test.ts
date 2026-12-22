import { afterEach, expect, spyOn, test } from "bun:test";
import { flush } from "solid-js";
import { api } from "~/lib/api";
import { toast } from "~/ui";
import { settle } from "~/ui/components/confirmState";
import { createConversationActions } from "./conversationActions";
import type { ChatMessage } from "./model";
import { createBranchingOps } from "./stream/branching";

const spies = [
  spyOn(toast, "success").mockReturnValue(0),
  spyOn(toast, "error").mockReturnValue(0),
];
const [success, error] = spies;
afterEach(() => spies.forEach((spy) => spy.mockClear()));

/** Deletes the thread's one message, saying yes to the dialog, over the thread `behind` if
 *  the room has moved there meanwhile. */
async function deleteMessage(behind = "c"): Promise<{ rewritten: boolean }> {
  let open = "c";
  const messages: ChatMessage[] = [
    { id: "m1", role: "user", content: "hello", createdAt: "" },
  ];
  let rewritten = false;
  const { removeMessage } = createBranchingOps({
    messages,
    setMessages: () => (rewritten = true),
    setUsage: () => null,
    setSnapshots: () => [],
    conversationId: () => open,
    holdThread: () => () => true,
    leftBehind: () => {},
    announceStart: () => () => {},
    sending: () => false,
    setSending: () => {},
    patchById: () => {},
    overrideSelection: () => null,
    driveRun: async () => {},
    reattachToLiveRun: async () => {},
    askRestore: async () => "cancel",
  });
  const actions = createConversationActions({
    conversationId: () => open,
    messages,
    speaker: () => "Talos",
    sending: () => false,
    removeMessage,
    browser: {} as never,
    showBrowser: () => {},
    onDeleted: () => {},
    openThread: () => {},
  });
  const deleting = actions.removeMessage("m1");
  flush();
  open = behind;
  settle("confirm");
  await deleting;
  return { rewritten };
}

test("a message that could not be deleted stays, and nothing says it went", async () => {
  const del = spyOn(api, "del").mockRejectedValue({
    status: 500,
    detail: "the store is read-only",
  });
  expect(await deleteMessage()).toEqual({ rewritten: false });
  expect(success).not.toHaveBeenCalled();
  expect(error).toHaveBeenCalledWith(
    "Couldn't delete the message. the store is read-only",
  );
  del.mockRestore();
});

test("the thread asked about is the one changed, whichever is open by the answer", async () => {
  const del = spyOn(api, "del").mockResolvedValue({ messages: [] });
  expect(await deleteMessage("another")).toEqual({ rewritten: false });
  expect(del).toHaveBeenCalledWith("/conversations/c/messages/m1");
  del.mockRestore();
});

test("one that was deleted says so", async () => {
  const del = spyOn(api, "del").mockResolvedValue({ messages: [] });
  expect(await deleteMessage()).toEqual({ rewritten: true });
  expect(success).toHaveBeenCalledWith("Message deleted");
  del.mockRestore();
});
