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
import { createDraft } from "~/lib/createDraft";

/** A whole number within `[min, max]`, or null when the field can't supply one.
 *  `Number("")` is 0, so a blanked field has to be rejected explicitly rather than read
 *  as zero. */
export function wholeNumber(
  raw: string,
  { min = 1, max = Number.MAX_SAFE_INTEGER } = {},
): number | null {
  const n = Number(raw.trim());
  if (raw.trim() === "" || !Number.isInteger(n) || n < min || n > max)
    return null;
  return n;
}

/** One preference's title and its explanation — the shape every block in a settings
 *  panel opens with. */
export function SettingHeader(props: {
  title: string;
  children: JSX.Element;
}): JSX.Element {
  return (
    <Stack gap={1}>
      <Text variant="label" tone="default">
        {props.title}
      </Text>
      <Text variant="caption" tone="dim">
        {props.children}
      </Text>
    </Stack>
  );
}

/** A whole-number preference with its own Save, enabled once the field differs from
 *  what is stored. Leaving with a typed value asks first. */
export function NumberSetting(props: {
  title: string;
  children: JSX.Element;
  /** What is stored now; null shows the placeholder. */
  stored: number | null;
  placeholder: string;
  min?: number;
  max?: number;
  /** A caption above the field. */
  label?: string;
  /** A switch between the explanation and the field. */
  toggle?: JSX.Element;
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
    <>
      <SettingHeader title={props.title}>{props.children}</SettingHeader>
      {props.toggle}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Row gap={2} align="end">
          <Stack gap={1}>
            <Show when={props.label}>
              <Text variant="label" tone="dim">
                {props.label}
              </Text>
            </Show>
            <div class="w-48">
              <Input
                type="number"
                inputmode="numeric"
                aria-label={props.label ?? props.title}
                min={String(props.min ?? 1)}
                max={props.max === undefined ? undefined : String(props.max)}
                value={draft.value()}
                onInput={(e) => draft.set(e.currentTarget.value)}
                placeholder={props.placeholder}
                disabled={props.disabled}
              />
            </div>
          </Stack>
          <Button
            variant="primary"
            type="submit"
            disabled={!dirty() || saving()}
          >
            {saving() ? "Saving…" : "Save"}
          </Button>
        </Row>
      </form>
    </>
  );
}
