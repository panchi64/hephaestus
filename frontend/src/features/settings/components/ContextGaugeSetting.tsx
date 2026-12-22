import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Input,
  Row,
  Stack,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { inertBand } from "../contextBands";
import { createDraft, type Draft } from "~/lib/createDraft";
import { saveChatSettings } from "../data";
import type { ChatSettings } from "../model";
import { SettingHeader, wholeNumber } from "./NumberSetting";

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
    <Stack gap={1}>
      <Text variant="label" tone="dim">
        {label}
      </Text>
      <div class="w-32">
        <Input
          type="number"
          inputmode="numeric"
          aria-label={label}
          min={min}
          max={max}
          value={draft.value()}
          onInput={(e) => draft.set(e.currentTarget.value)}
          placeholder={placeholder}
        />
      </div>
    </Stack>
  );

  return (
    <>
      <SettingHeader title="Context bar">
        The context bar under the message box shows how full the model's context
        window is. Its figure stays grey while there's room, turns amber at the
        first percentage and red at the second.
      </SettingHeader>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Row gap={4} align="end" class="flex-wrap">
          {field("Amber at (% of context)", warn, "1", "99", "75")}
          {field("Red at (% of context)", alert, "2", "100", "90")}
          <Button
            variant="primary"
            type="submit"
            disabled={!dirty() || saving()}
          >
            {saving() ? "Saving…" : "Save"}
          </Button>
        </Row>
      </form>
      {/* A band above the compaction point is never reached on a thread that compacts.
          Stated where both numbers can be edited, and never auto-corrected. */}
      <Show when={inert()}>
        {(band) => (
          <Text variant="caption" tone="dim">
            Note: threads compact at {band().fold}% of the window, so the red
            band at {band().at}% is only reached on a thread with
            auto-compaction switched off.
          </Text>
        )}
      </Show>
    </>
  );
}
