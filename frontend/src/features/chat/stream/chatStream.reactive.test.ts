import { describe, expect, test } from "bun:test";
import {
  createEffect,
  createRoot,
  createSignal,
  flush,
  OBSERVE,
} from "solid-js";
import type { RunEvent } from "~/lib/stream";
import { emptyInbox, type InboxState } from "../inbox";
import { toMessage } from "../data/messages";
import { OPERATOR_STOP_DETAIL } from "../data/stopMarker";
import type { ChatMessage } from "../model";
import { createThreadBinding } from "./binding";
import { createFolder, type FoldState } from "./fold";
import { adoptLiveIdentity } from "./reseatIdentity";
import { markStopped } from "./stopped";
import {
  createPatchById,
  createTranscript,
  reconcileTranscript,
} from "./patch";

const turn = (): ChatMessage[] => [
  { id: "u1", role: "user", content: "go on", createdAt: "" },
  {
    id: "a-live-1",
    role: "assistant",
    content: "",
    blocks: [],
    streaming: true,
    createdAt: "",
  },
];

function harness() {
  const { messages, setMessages, inOneWrite } = createTranscript();
  setMessages(reconcileTranscript(turn()));
  let inbox: InboxState = emptyInbox;
  const state: FoldState = {
    maxFoldedSeq: 0,
    foldTarget: null,
    tasksRevision: 0,
    planRevision: 0,
    activeRunId: "run-1",
    runKind: null,
    epoch: 0,
    replayThrough: 0,
  };
  const patchById = createPatchById(setMessages);
  const fold = createFolder({
    state,
    patchById,
    setMessages,
    inbox: {
      get: () => inbox,
      set: (next) => {
        inbox = next;
      },
    },
    setSnapshots: () => {},
    setTasks: () => {},
    setPlan: () => {},
    setPermission: () => {},
    setUsage: () => {},
    setStats: () => {},
    setErrored: () => {},
    setTitlePending: () => {},
  });
  return { messages, setMessages, inOneWrite, patchById, state, fold };
}

let seq = 0;
const delta = (text: string): RunEvent => ({
  type: "answer.delta",
  seq: ++seq,
  ts: "",
  text,
});

const textOf = (m: ChatMessage | undefined): string =>
  (m?.blocks ?? []).map((b) => (b.kind === "text" ? b.text : "")).join("");

/** Runs `body` under an owner, then disposes it once the writes have settled. */
function owned(body: () => void): void {
  const dispose = createRoot((d) => d);
  body();
  flush();
  dispose();
}

// The server build applies writes at once and runs no effects, so these only mean
// something under `bun run test:reactive`.
describe.skipIf(!OBSERVE)(
  "the live transcript under Solid's deferred reads",
  () => {
    test("every event folded in one synchronous chunk lands", () => {
      owned(() => {
        const h = harness();
        const chunk: RunEvent[] = [
          delta("Hel"),
          {
            type: "message.queued",
            seq: ++seq,
            ts: "",
            message_id: "q1",
            text: "and then?",
          },
          { type: "message.injected", seq: ++seq, ts: "", message_id: "q1" },
          delta("lo"),
        ];
        for (const ev of chunk) h.fold("a-live-1", ev);

        expect(h.messages.map((m) => m.role)).toEqual([
          "user",
          "assistant",
          "user",
          "assistant",
        ]);
        expect(textOf(h.messages[1])).toBe("Hel");
        expect(h.messages[2].content).toBe("and then?");
        // The delta after the boundary reaches the bubble the injection just opened.
        expect(h.messages[3].id).toBe(h.state.foldTarget ?? "");
        expect(textOf(h.messages[3])).toBe("lo");
      });
    });

    test("a backlog folds in one render and lands as it would event by event", () => {
      const h = harness();
      const renders: number[] = [];
      const dispose = createRoot((d) => {
        createEffect(
          () => h.messages.map((m) => m.blocks?.length ?? 0),
          (sizes) => {
            renders.push(sizes.length);
          },
        );
        return d;
      });
      flush();
      renders.length = 0;
      const call = (id: string): RunEvent[] => [
        delta(`before ${id}`),
        {
          type: "tool.started",
          seq: ++seq,
          ts: "",
          tool_call_id: id,
          name: "files_read_file",
          args: {},
        },
        {
          type: "tool.completed",
          seq: ++seq,
          ts: "",
          tool_call_id: id,
          name: "files_read_file",
          result: `read ${id}`,
        },
      ];
      const backlog: RunEvent[] = [
        ...call("t1"),
        {
          type: "message.queued",
          seq: ++seq,
          ts: "",
          message_id: "q2",
          text: "and then?",
        },
        { type: "message.injected", seq: ++seq, ts: "", message_id: "q2" },
        ...call("t2"),
      ];
      h.inOneWrite(() => {
        for (const ev of backlog) h.fold("a-live-1", ev);
      });

      expect(renders).toEqual([4]);
      expect(textOf(h.messages[1])).toBe("before t1");
      expect(textOf(h.messages[3])).toBe("before t2");
      const results = h.messages.flatMap((m) =>
        (m.blocks ?? []).flatMap((b) =>
          b.kind === "tool" ? [`${b.tool.status} ${b.tool.result}`] : [],
        ),
      );
      expect(results).toEqual(["ok read t1", "ok read t2"]);
      // Closed again: the next write renders by itself.
      h.fold("a-live-1", delta(" more"));
      expect(textOf(h.messages[3])).toBe("before t2 more");
      dispose();
    });

    test("a reseat onto the backend's ids keeps the finished turn's identity", () => {
      owned(() => {
        const h = harness();
        h.fold("a-live-1", delta("done"));
        const live = h.messages[1];
        const next: ChatMessage[] = [
          { id: "u1", role: "user", content: "go on", createdAt: "" },
          {
            id: "m-42",
            role: "assistant",
            content: "done",
            blocks: [{ kind: "text", id: "b-9", text: "done" }],
            createdAt: "",
          },
        ];
        const renames = adoptLiveIdentity(h.messages, next);
        expect(renames).toEqual([[1, "m-42"]]);
        h.setMessages((m) => {
          for (const [i, id] of renames) m[i].id = id;
        });
        h.setMessages(reconcileTranscript(next));

        expect(h.messages[1]).toBe(live);
        expect(h.messages[1].id).toBe("m-42");
        expect(h.messages[1].streaming).toBeUndefined();
        expect(textOf(h.messages[1])).toBe("done");
      });
    });

    test("a stopped answer keeps its text and marker as the thread is re-read", () => {
      owned(() => {
        const h = harness();
        h.fold("a-live-1", delta("half an ans"));
        const live = h.messages[1];
        const block = live.blocks?.[0];
        h.fold("a-live-1", {
          type: "tool.preparing",
          seq: ++seq,
          ts: "",
          tool_call_id: "cut",
          name: "web_search",
          args_chars: 4,
        });
        expect(live.blocks).toHaveLength(2);
        h.setMessages((m) => {
          markStopped(m, "a-live-1");
        });
        expect(live.blocks).toHaveLength(1);
        expect(textOf(live)).toBe("half an ans");
        expect(live.blockedDetail).toBe(OPERATOR_STOP_DETAIL);

        const next = [
          toMessage({ id: "u1", role: "user", content: "go on", tools: [] }),
          toMessage({
            id: "m-42",
            role: "assistant",
            content: "half an ans",
            tools: [],
            segments: [{ kind: "text", text: "half an ans" }],
            blocked_reason: OPERATOR_STOP_DETAIL,
          }),
        ];
        const renames = adoptLiveIdentity(h.messages, next);
        h.setMessages((m) => {
          for (const [i, id] of renames) m[i].id = id;
        });
        h.setMessages(reconcileTranscript(next));

        // The same row and block, so nothing on screen is remounted.
        expect(h.messages[1]).toBe(live);
        expect(h.messages[1].blocks?.[0]).toBe(block);
        expect(textOf(h.messages[1])).toBe("half an ans");
        expect(h.messages[1].blocked).toBe(true);
        expect(h.messages[1].blockedDetail).toBe(OPERATOR_STOP_DETAIL);
      });
    });

    test("the thread binding seeds from its effect and leaves a live thread alone", () => {
      const { messages, setMessagesUnflushed } = createTranscript();
      const [key, setKey] = createSignal<string | null>(null);
      const [initial, setInitial] = createSignal<ChatMessage[] | undefined>(
        undefined,
      );
      const binds: (string | null)[] = [];
      const state: FoldState = {
        maxFoldedSeq: 7,
        foldTarget: null,
        tasksRevision: 0,
        planRevision: 0,
        activeRunId: null,
        runKind: null,
        epoch: 0,
        replayThrough: 0,
      };
      const dispose = createRoot((d) => {
        createThreadBinding({
          key,
          initial,
          messages,
          boundTo: () => binds.at(-1) ?? null,
          onBind: (id) => {
            binds.push(id);
          },
          supersede: () => {},
          setSending: () => {},
          state,
          setMessages: setMessagesUnflushed,
          setUsage: () => {},
          setStats: () => {},
          setSnapshots: () => {},
          setTasks: () => {},
          setPlan: () => {},
        });
        return d;
      });
      flush();
      expect(messages).toEqual([]);

      // Bound to a thread whose history is still loading: no seed and no backfill yet.
      setKey("c1");
      flush();
      expect(binds).toEqual([null, "c1"]);
      expect(state.maxFoldedSeq).toBe(0);

      // A refetch of the open, non-empty thread must not re-seed over it.
      setKey(null);
      flush();
      const live = turn();
      setMessagesUnflushed(reconcileTranscript(live));
      flush();
      setInitial([live[0]]);
      flush();
      expect(messages.map((m) => m.id)).toEqual(["u1", "a-live-1"]);
      dispose();
    });

    test("a patch after an insertion above its message still finds it", () => {
      owned(() => {
        const h = harness();
        h.patchById("a-live-1", (m) => {
          m.content = "first";
        });
        // Shifts the hinted index by one, so the next patch has to miss the hint.
        h.setMessages((m) => {
          m.splice(0, 0, {
            id: "n1",
            role: "notice",
            content: "",
            createdAt: "",
          });
        });
        h.patchById("a-live-1", (m) => {
          m.content += " second";
        });

        expect(h.messages.map((m) => m.id)).toEqual(["n1", "u1", "a-live-1"]);
        expect(h.messages[0].content).toBe("");
        expect(h.messages[2].content).toBe("first second");
      });
    });
  },
);
