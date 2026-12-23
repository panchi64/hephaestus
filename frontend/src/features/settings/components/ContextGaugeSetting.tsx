import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Input,
  SettingRow,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { inertBand } from "../contextBands";
import { createDraft, type Draft } from "~/lib/createDraft";
import { saveChatSettings } from "../data";
import { wholeNumber, type ChatSettings } from "../model";

const percent = (fraction: number): string =>
  String(Math.round(fraction * 100));

/** The two context-bar thresholds, saved together because the pair is only valid in
 *  order. */
export function ContextGaugeSetting(props: {
  settings: ChatSettings;
}): JSX.Element {
  const warn = createDraft(() => percent(props.settings.contextWarnThreshold));
  const alert = createDraft(() =>
    percent(props.settings.contextAlertThreshold),
  );
  const [saving, setSaving] = createSignal(false);
  const dirty = (): boolean => warn.dirty() || alert.dirty();
  useUnsavedGuard(dirty);
  // Read from what is stored, not the fields: a half-typed value would flicker the note.
  const inert = () =>
    inertBand({
      foldEnabled: props.settings.autoCompactEnabled,
      foldThreshold: props.settings.autoCompactThreshold,
      alert: props.settings.contextAlertThreshold,
    });

  const save = async () => {
    if (!dirty() || saving()) return;
    const sent = { warn: warn.value(), alert: alert.value() };
    // At 100 the amber band would be unreachable.
    const low = wholeNumber(sent.warn, { max: 99 });
    const high = wholeNumber(sent.alert, { min: 2, max: 100 });
    if (low === null || high === null) {
      toast.error("Enter whole percentages: amber 1–99, red 2–100.");
      return;
    }
    // The backend owns this rule; checked here for immediate feedback.
    if (low >= high) {
      toast.error("The amber percentage must be below the red percentage.");
      return;
    }
    setSaving(true);
    try {
      const saved = await saveChatSettings({
        contextWarnThreshold: low / 100,
        contextAlertThreshold: high / 100,
      });
      warn.keep(percent(saved.contextWarnThreshold), sent.warn);
      alert.keep(percent(saved.contextAlertThreshold), sent.alert);
      toast.success("Context bar updated");
    } catch (err) {
      toast.error(`Couldn't update the context bar. ${errorText(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const field = (
    label: string,
    draft: Draft,
    min: string,
    max: string,
    placeholder: string,
  ): JSX.Element => (
    <span class="flex items-center gap-2">
      <Text variant="micro" tone="dim">
        {label}
      </Text>
      <Input
        type="number"
        inputmode="numeric"
        fieldClass="w-20"
        aria-label={`${label} at (% of context)`}
        min={min}
        max={max}
        value={draft.value()}
        onInput={(e) => draft.set(e.currentTarget.value)}
        placeholder={placeholder}
      />
    </span>
  );

  return (
    <SettingRow
      label="Context bar colors"
      description="How full the context gets before the gauge under the message box turns amber, then red."
      below={
        // Stated where both numbers can be edited, and never auto-corrected.
        <Show when={inert()}>
          {(band) => (
            <Text variant="caption" tone="dim" as="p" class="mt-2">
              Threads compact at {band().fold}% of the window, so the red band
              at {band().at}% is only reached on a thread with auto-compaction
              switched off.
            </Text>
          )}
        </Show>
      }
    >
      <form
        class="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        {field("Amber", warn, "1", "99", "75")}
        {field("Red", alert, "2", "100", "90")}
        <Text variant="micro" tone="dim" class="w-6">
          %
        </Text>
        <Button type="submit" disabled={!dirty() || saving()}>
          {saving() ? "Saving…" : "Save"}
        </Button>
      </form>
    </SettingRow>
  );
}
