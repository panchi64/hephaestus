import { createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { errorText, Panel, Resource, Stack, Toggle, toast } from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  refreshChatSettings,
  saveChatSettings,
  useChatSettings,
} from "../data";
import { DEFAULT_SUBAGENT_LIMIT, type ChatSettings } from "../model";
import { ContextGaugeSetting } from "./ContextGaugeSetting";
import { NumberSetting } from "./NumberSetting";

const Rule = (): JSX.Element => <div class="border-line border-t" />;

/** Operator preferences for how a turn runs. */
export function ChatSection(): JSX.Element {
  const settings = useChatSettings();
  return (
    <Stack gap={6}>
      <SettingsPageHeader section="chat" />
      <Panel>
        <Resource
          data={settings}
          errorMessage="Couldn't read these settings"
          onRetry={refreshChatSettings}
        >
          {(loaded) => <ChatForm settings={loaded()} />}
        </Resource>
      </Panel>
    </Stack>
  );
}

/** A switch that saves as it is flipped, and flips back if the save fails. */
function createSavingSwitch(
  stored: () => boolean,
  save: (on: boolean) => Promise<unknown>,
  what: string,
): { on: () => boolean; flip: (next: boolean) => Promise<void> } {
  // A memo, so another field's save, which re-reads every setting, doesn't reset the switch.
  const read = createMemo(() => stored());
  const [on, setOn] = createSignal(() => read());
  return {
    on,
    flip: async (next) => {
      setOn(next);
      try {
        await save(next);
      } catch (err) {
        setOn(!next);
        toast.error(`Couldn't update ${what}. ${errorText(err)}`);
      }
    },
  };
}

function ChatForm(props: { settings: ChatSettings }): JSX.Element {
  const cap = createSavingSwitch(
    () => props.settings.subagentMaxConcurrent !== null,
    // Off sends `null` (remove the cap), not an omission.
    (on) =>
      saveChatSettings({
        subagentMaxConcurrent: on ? DEFAULT_SUBAGENT_LIMIT : null,
      }),
    "the sub-agent limit",
  );
  const autoCompact = createSavingSwitch(
    () => props.settings.autoCompactEnabled,
    (on) => saveChatSettings({ autoCompactEnabled: on }),
    "auto-compaction",
  );

  const saveInactivityTimeout = async (n: number) =>
    (await saveChatSettings({ inactivityTimeoutS: n })).inactivityTimeoutS;
  const saveFirstTokenTimeout = async (n: number) =>
    (await saveChatSettings({ firstTokenTimeoutS: n })).firstTokenTimeoutS;
  const saveSubagentCap = async (n: number) =>
    (await saveChatSettings({ subagentMaxConcurrent: n }))
      .subagentMaxConcurrent;
  // Stored as a fraction, edited as a percentage.
  const saveAutoCompactAt = async (n: number) =>
    Math.round(
      (await saveChatSettings({ autoCompactThreshold: n / 100 }))
        .autoCompactThreshold * 100,
    );
  const saveWorkSummary = async (n: number) =>
    (await saveChatSettings({ workSummaryIdleMinutes: n }))
      .workSummaryIdleMinutes;

  return (
    <Stack gap={3}>
      <NumberSetting
        title="Inactivity timeout"
        stored={props.settings.inactivityTimeoutS}
        placeholder="120"
        invalid="Enter whole seconds (1 or more)."
        noun="Inactivity timeout"
        save={saveInactivityTimeout}
      >
        How long a run may go without producing anything before it is stopped,
        in seconds. A long generation (a big file write, a long tool call) needs
        more than the default: raise it so a slow turn isn't cut off, or lower
        it to give up on a stuck one sooner.
      </NumberSetting>

      <Rule />

      <NumberSetting
        title="First-token wait"
        stored={props.settings.firstTokenTimeoutS}
        placeholder="600"
        invalid="Enter whole seconds (1 or more)."
        noun="First-token wait"
        save={saveFirstTokenTimeout}
      >
        How long a turn waits, in seconds, for the model to start answering
        while it reads the prompt. A local model reading a long thread can be
        silent for minutes; the inactivity timeout does not count that wait.
        Raise it if long threads stop before the first word.
      </NumberSetting>

      <Rule />

      <NumberSetting
        title="Sub-agents at once"
        stored={props.settings.subagentMaxConcurrent ?? DEFAULT_SUBAGENT_LIMIT}
        placeholder={String(DEFAULT_SUBAGENT_LIMIT)}
        label="At most"
        disabled={!cap.on()}
        invalid="Enter a whole number of sub-agents (1 or more)."
        noun="Sub-agent limit"
        save={saveSubagentCap}
        toggle={
          <Toggle
            checked={cap.on()}
            onChange={(on) => void cap.flip(on)}
            label="Set my own limit on how many sub-agents run at once"
          />
        }
      >
        Talos can hand pieces of work to sub-agents that do them on their own,
        and decides how many the work splits into. Up to 8 run at once unless
        you set a different limit; each spends model requests of its own, so
        this caps how much can be running while you're not watching. At the
        limit, Talos is told to wait, not refused: it launches the next one as
        one finishes.
      </NumberSetting>

      <Rule />

      <ContextGaugeSetting settings={props.settings} />

      <Rule />

      <NumberSetting
        title="Auto-compact threads"
        stored={Math.round(props.settings.autoCompactThreshold * 100)}
        placeholder="80"
        max={100}
        label="Trigger at (% of context)"
        disabled={!autoCompact.on()}
        invalid="Enter a whole percentage between 1 and 100."
        noun="Auto-compaction trigger"
        save={saveAutoCompactAt}
        toggle={
          <Toggle
            checked={autoCompact.on()}
            onChange={(on) => void autoCompact.flip(on)}
            label="Compact older turns into a summary when the context fills"
          />
        }
      >
        When a thread nears the model's context limit, its earlier turns are
        compacted into a summary and the thread carries on. Your transcript
        keeps everything: only what the model re-reads is condensed. Off, a full
        thread stops at the limit and you start a new one or rewind.
      </NumberSetting>

      <Rule />

      <NumberSetting
        title="Thread recap"
        stored={props.settings.workSummaryIdleMinutes}
        placeholder="15"
        max={1440}
        label="Write it after (minutes idle)"
        invalid="Enter a whole number of minutes between 1 and 1440."
        noun="Thread recap"
        save={saveWorkSummary}
      >
        When you come back to a thread after a while, a short account of what
        was done sits above the transcript. It is written once the thread has
        been quiet for the time below, and rewritten each time it goes quiet
        again. The recap appears only after an hour away.
      </NumberSetting>
    </Stack>
  );
}
