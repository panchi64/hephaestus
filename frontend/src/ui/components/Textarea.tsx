import { Show, omit } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";

export interface TextareaProps extends JSX.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  invalid?: boolean;
  hint?: string;
  /** The text is a template or code, so it is set in mono. */
  code?: boolean;
}

/** Multi-line text control, sharing the Input field treatment. */
export function Textarea(props: TextareaProps): JSX.Element {
  const rest = omit(props, "label", "invalid", "hint", "code", "class");
  return (
    <label class="flex flex-col gap-1">
      <Show when={props.label}>
        <Text variant="label" tone="dim">
          {props.label}
        </Text>
      </Show>
      <textarea
        class={cx(
          "w-full resize-y bg-raised border border-transparent px-3 py-2 text-body text-bright placeholder:text-dim outline-none transition-colors disabled:opacity-40",
          props.code ? "font-mono" : "font-sans",
          props.invalid ? "border-alert" : "border-line",
          props.class,
        )}
        aria-invalid={props.invalid ? "true" : undefined}
        {...rest}
      />
      <Show when={props.hint}>
        <Text variant="caption" tone={props.invalid ? "alert" : "dim"}>
          {props.hint}
        </Text>
      </Show>
    </label>
  );
}
