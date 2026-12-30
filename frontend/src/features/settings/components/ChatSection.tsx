import { createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  errorText,
  Resource,
  SettingList,
  SettingRow,
  Stack,
  Toggle,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { folderNotice, setFolderNotice } from "~/lib/stores/folderNotice";
import {
  refreshChatSettings,
  saveChatSettings,
  useChatSettings,
} from "../data";
import { DEFAULT_SUBAGENT_LIMIT, type ChatSettings } from "../model";
import { ContextGaugeSetting } from "./ContextGaugeSetting";
import { NumberSetting } from "./NumberSetting";

/** Operator preferences for how a turn runs. */
export function ChatSection(): JSX.Element {
  const settings = useChatSettings();
  return (
    <Stack gap={6}>
      <SettingsPageHeader section="chat" />
      <Resource
        data={settings}
        errorMessage="Couldn't read these settings"
        onRetry={refreshChatSettings}
      >
        {(loaded) => <ChatForm settings={loaded()} />}
      </Resource>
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
    <Stack gap={4}>
      <SettingList label="Timeouts">
        <NumberSetting
          title="First-token wait"
          description="How long a turn waits for the model to start answering. Raise it if long threads stop before the first word."
          hint="A local model reading a long thread can be silent for minutes while it reads the prompt. The inactivity timeout doesn't count that wait."
          stored={props.settings.firstTokenTimeoutS}
          placeholder="600"
          unit="s"
          invalid="Enter whole seconds (1 or more)."
          noun="First-token wait"
          save={saveFirstTokenTimeout}
        />
        <NumberSetting
          title="Inactivity timeout"
          description="How long a run may produce nothing before it is stopped."
          hint="A long generation, such as a big file write or a long tool call, needs more than the default. Raise it so a slow turn isn't cut off, or lower it to give up on a stuck one sooner."
          stored={props.settings.inactivityTimeoutS}
          placeholder="120"
          unit="s"
          invalid="Enter whole seconds (1 or more)."
          noun="Inactivity timeout"
          save={saveInactivityTimeout}
        />
      </SettingList>

      <SettingList label="Context">
        <SettingRow
          label="Compact automatically"
          description="Summarizes older turns when a thread nears its context limit. Off, a full thread stops there."
          hint="Your transcript keeps everything: only what the model re-reads is condensed. With this off, a full thread needs a new thread or a rewind."
        >
          <Toggle
            aria-label="Compact automatically"
            checked={autoCompact.on()}
            onChange={(on) => void autoCompact.flip(on)}
          />
        </SettingRow>
        <NumberSetting
          title="Compact at"
          description="How full the context gets before that happens."
          stored={Math.round(props.settings.autoCompactThreshold * 100)}
          placeholder="80"
          unit="%"
          max={100}
          disabled={!autoCompact.on()}
          invalid="Enter a whole percentage between 1 and 100."
          noun="Auto-compaction trigger"
          save={saveAutoCompactAt}
        />
        <ContextGaugeSetting settings={props.settings} />
      </SettingList>

      <SettingList label="Sub-agents">
        <SettingRow
          label="Limit sub-agents"
          description={`Set your own limit on how many run at once. Off, up to ${DEFAULT_SUBAGENT_LIMIT} do.`}
          hint="Talos can hand pieces of work to sub-agents and decides how many the work splits into. Each spends model requests of its own. At the limit Talos waits, and launches the next one as one finishes."
        >
          <Toggle
            aria-label="Limit sub-agents"
            checked={cap.on()}
            onChange={(on) => void cap.flip(on)}
          />
        </SettingRow>
        <NumberSetting
          title="At most"
          description="Sub-agents running at the same time."
          stored={
            props.settings.subagentMaxConcurrent ?? DEFAULT_SUBAGENT_LIMIT
          }
          placeholder={String(DEFAULT_SUBAGENT_LIMIT)}
          disabled={!cap.on()}
          invalid="Enter a whole number of sub-agents (1 or more)."
          noun="Sub-agent limit"
          save={saveSubagentCap}
        />
      </SettingList>

      <SettingList label="Folders">
        <SettingRow
          label="Warn before adding a folder"
          description="Says that Talos works on the real files, before you choose a folder for a thread. Kept for this browser."
        >
          <Toggle
            aria-label="Warn before adding a folder"
            checked={folderNotice()}
            onChange={setFolderNotice}
          />
        </SettingRow>
      </SettingList>

      <SettingList label="Recap">
        <NumberSetting
          title="Write a recap after"
          description="How long a thread must be quiet before Talos writes a short account of it."
          hint="It is rewritten each time the thread goes quiet again, and shown above the transcript when you come back after an hour or more."
          stored={props.settings.workSummaryIdleMinutes}
          placeholder="15"
          unit="min"
          max={1440}
          invalid="Enter a whole number of minutes between 1 and 1440."
          noun="Thread recap"
          save={saveWorkSummary}
        />
      </SettingList>
    </Stack>
  );
}
