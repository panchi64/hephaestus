import { createSignal } from "solid-js";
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
import { createDraft } from "~/lib/createDraft";
import { wholeNumber } from "../model";

/** A whole-number preference with its own Save, enabled once the field differs from
 *  what is stored. Leaving with a typed value asks first. */
export function NumberSetting(props: {
  title: string;
  description: string;
  hint?: string;
  /** What is stored now; null shows the placeholder. */
  stored: number | null;
  placeholder: string;
  /** What the figure counts, after the field: `s`, `%`, `min`. */
  unit?: string;
  min?: number;
  max?: number;
  disabled?: boolean;
  /** What the operator is told when the field holds no number in range. */
  invalid: string;
  /** The thing being set, for the success and failure toasts. */
  noun: string;
  save: (value: number) => Promise<number | null>;
}): JSX.Element {
  const text = (n: number | null): string => (n === null ? "" : String(n));
  const draft = createDraft(() => text(props.stored));
  const [saving, setSaving] = createSignal(false);
  const dirty = (): boolean => !props.disabled && draft.dirty();
  useUnsavedGuard(dirty);

  const save = async () => {
    if (!dirty() || saving()) return;
    const sent = draft.value();
    const n = wholeNumber(sent, {
      min: props.min ?? 1,
      max: props.max,
    });
    if (n === null) {
      toast.error(props.invalid);
      return;
    }
    setSaving(true);
    try {
      const saved = await props.save(n);
      draft.keep(text(saved), sent);
      toast.success(`${props.noun} updated`);
    } catch (err) {
      toast.error(
        `Couldn't update the ${props.noun.toLowerCase()}. ${errorText(err)}`,
      );
    } finally {
      setSaving(false);
    }
  };
  return (
    <SettingRow
      label={props.title}
      description={props.description}
      hint={props.hint}
    >
      <form
        class="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Input
          type="number"
          inputmode="numeric"
          fieldClass="w-20"
          aria-label={props.title}
          min={String(props.min ?? 1)}
          max={props.max === undefined ? undefined : String(props.max)}
          value={draft.value()}
          onInput={(e) => draft.set(e.currentTarget.value)}
          placeholder={props.placeholder}
          disabled={props.disabled}
        />
        <Text variant="micro" tone="dim" class="w-6">
          {props.unit ?? ""}
        </Text>
        <Button type="submit" disabled={!dirty() || saving()}>
          {saving() ? "Saving…" : "Save"}
        </Button>
      </form>
    </SettingRow>
  );
}
