import { createEffect, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useNavigate } from "@solidjs/router";
import { Composer, toast } from "~/ui";
import {
  overviewBand,
  refreshOverview,
  useActiveRuns,
  useOverview,
} from "../data";
import {
  buildActivity,
  degraded,
  homeDigest,
  overallStatus,
} from "../activity";
import { dayPartOf, pickGreeting } from "../greetings";
import { HomePlate } from "../components/HomePlate";
import { ActivityLedger } from "../components/ActivityLedger";
import { SystemFooter } from "../components/SystemFooter";
// The overview is a launchpad INTO chat, so it reads the chat feature's data seam
// directly (one source of truth for threads and entry intents). The model selection is
// global app state; the picker is the shared `ModelPicker`.
import {
  openConversation,
  startConversation,
  useChatSessions,
} from "~/features/chat/data";
import {
  effectiveContextWindow,
  sendBlockedReason,
  effectiveSelection,
  selectedModelLabel,
} from "~/lib/stores/models";
import { ModelPicker } from "~/app/ModelPicker";
import { createComposerAttachments } from "~/features/uploads/data";
import { createComposerCommands } from "~/features/chat/commands/useComposerCommands";
import {
  parsePermissionLevel,
  type PermissionLevel,
} from "~/features/chat/model";
import { stagedProjectId } from "~/lib/stores/stagedProject";
import { createSettled } from "~/lib/settled";
import { readLS, writeLS } from "~/lib/storage";
import { useNow } from "~/lib/useNow";

const ACTIVITY_LIMIT = 8;

const GREETING_KEY = "heph.home.greeting";

const DATE_FORMAT = new Intl.DateTimeFormat("en-GB", {
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});

/** The launchpad. */
export function DashboardScreen(): JSX.Element {
  const navigate = useNavigate();
  const overview = useOverview();
  const settledOverview = createSettled(overview);
  const settledRuns = createSettled(useActiveRuns());
  const sessions = useChatSessions();
  // Files attached on the launchpad ride into the conversation's first turn.
  const attachments = createComposerAttachments();

  // A minute is fine enough for the date, the time of day and the failure window, and
  // keeps a page left open overnight from showing yesterday.
  const now = useNow(60_000);
  const dayPart = createMemo(() => dayPartOf(new Date(now())));
  // Re-drawn only when the day part turns, so the line never changes under the eye.
  const greeting = createMemo(() => {
    void dayPart();
    return pickGreeting(new Date(), readLS(GREETING_KEY));
  });
  createEffect(greeting, (g) => writeLS(GREETING_KEY, g));
  const today = createMemo(() =>
    DATE_FORMAT.format(new Date(now())).replaceAll(",", ""),
  );

  // Settled copies: the plate, digest and ledger sit outside the footer's boundary
  // and must not wait on the polled reads.
  const caps = () => settledOverview.value()?.capabilities ?? [];
  const lit = createMemo(() => degraded(caps()));
  const activity = createMemo(() =>
    buildActivity(
      sessions() ?? [],
      settledRuns.value() ?? [],
      ACTIVITY_LIMIT,
      now(),
    ),
  );

  const digest = () =>
    homeDigest({
      ...activity().counts,
      critical: lit().filter((c) => c.critical),
    });

  const plateStatus = () => {
    const s = overallStatus(caps());
    if (s === "nominal") return undefined;
    const triggering = lit().filter((c) =>
      s === "warn" ? c.critical : c.status === "alert",
    );
    return {
      tone: s,
      label: s === "alert" ? "System alert" : "System warning",
      reason: triggering.map((c) => `${c.label}: ${c.detail}`).join(" · "),
    };
  };

  const eyebrow = () => {
    const o = settledOverview.value();
    return o ? `HEPH ${o.version} · ${today()}` : undefined;
  };

  /**
   * The launchpad's `/` menu. No `@` beside it: that browses a thread's own files, and
   * there is no thread here yet. The route withholds `compact`, `fork` and `retitle`
   * without a conversation; `level` is staged onto the handoff and applied as the
   * thread is created.
   */
  const commands = createComposerCommands(
    () => null,
    // The project staged for the next thread, so a repository's own `.claude/commands`
    // are offered here too — from the operator's checkout, since no worktree exists yet.
    () => stagedProjectId() ?? null,
    {
      // Unreachable without a conversation; wired so an unexpected id does nothing.
      compact: () => {},
      fork: () => {},
      retitle: () => {},
      // Already here: an empty composer on the launchpad is a new thread.
      newThread: () => {},
      setPermissionLevel: (level) => {
        const parsed = parsePermissionLevel(level);
        if (parsed) setPendingLevel(parsed);
        else toast.error(`"${level}" isn't a permission level.`);
      },
    },
  );
  const [pendingLevel, setPendingLevel] = createSignal<
    PermissionLevel | undefined
  >();

  const handleStart = (text: string, attachmentIds: string[]) => {
    const intent = commands.consume(text);
    // `/level auto` on its own is not a message: the level is staged and there is
    // nothing to open a thread with. Clearing the composer is the feedback.
    if (intent.kind === "acted") return;
    startConversation(text, effectiveSelection(), attachmentIds, {
      command: intent.command,
      permissionLevel: pendingLevel(),
    });
    navigate("/chat");
  };
  const openThread = (id: string) => {
    openConversation(id);
    navigate("/chat");
  };

  return (
    // Centred as one block; a long ledger fills the page and scrolls.
    <div class="mx-auto flex min-h-full w-full max-w-[880px] flex-col justify-center py-8">
      <HomePlate
        eyebrow={eyebrow()}
        greeting={greeting()}
        digest={digest()}
        status={plateStatus()}
      />

      {/* The focal point, and the only framed object on the page. It always opens a
          new thread, so it carries no echo of an existing one's ask: those live in
          the ledger below. */}
      <div class="mt-6">
        <Composer
          size="lg"
          title="Talos · ready"
          autofocus
          storageKey="home-new"
          placeholder="Ask anything, request a summary, or describe a task…"
          onSend={handleStart}
          attachments={attachments}
          menu={commands}
          sendBlocked={sendBlockedReason()}
          trailing={<ModelPicker />}
        />
      </div>

      <div class="mt-8">
        <ActivityLedger
          activity={activity()}
          loading={sessions() === undefined}
          onOpen={openThread}
        />
      </div>

      <div class="mt-8">
        <SystemFooter
          overview={overview}
          degraded={lit()}
          onRetry={refreshOverview}
          band={(o) =>
            overviewBand(o, selectedModelLabel(), effectiveContextWindow())
          }
        />
      </div>
    </div>
  );
}
