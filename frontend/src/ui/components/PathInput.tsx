import { Show, createSignal, createUniqueId } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button } from "./Button";
import { Input } from "./Input";
import { Row } from "../primitives/Row";
import { Stack } from "../primitives/Stack";
import { Text } from "../primitives/Text";

export interface PathInputProps {
  label?: string;
  placeholder?: string;
  hint?: string;
  invalid?: boolean;
  disabled?: boolean;
  value: string;
  onChange: (next: string) => void;
  /** Opens a chooser and resolves to the chosen path, or null when cancelled. Without it
   *  there is no Browse. */
  onBrowse?: () => Promise<string | null>;
  browseLabel?: string;
}

/** A path on disk: always typable, with Browse beside it when the caller can open a chooser. */
export function PathInput(props: PathInputProps): JSX.Element {
  const hintId = createUniqueId();
  const [browsing, setBrowsing] = createSignal(false);

  async function browse(): Promise<void> {
    if (browsing() || !props.onBrowse) return;
    setBrowsing(true);
    try {
      const picked = await props.onBrowse();
      // A cancelled dialog leaves whatever was typed — it isn't a clear command.
      if (picked) props.onChange(picked);
    } finally {
      setBrowsing(false);
    }
  }

  return (
    <Stack gap={1}>
      <Row gap={2} align="end">
        <Input
          label={props.label}
          placeholder={props.placeholder}
          aria-describedby={props.hint ? hintId : undefined}
          fieldClass="min-w-0 flex-1"
          invalid={props.invalid}
          disabled={props.disabled}
          value={props.value}
          onInput={(e) => props.onChange(e.currentTarget.value)}
        />
        <Show when={props.onBrowse}>
          <Button
            variant="ghost"
            leading="library"
            class="shrink-0"
            disabled={props.disabled || browsing()}
            onClick={() => void browse()}
          >
            {browsing() ? "Choosing…" : (props.browseLabel ?? "Browse")}
          </Button>
        </Show>
      </Row>
      {/* Under the row rather than in the field, whose bottom Browse lines up with. */}
      <Show when={props.hint}>
        <Text
          id={hintId}
          variant="caption"
          tone={props.invalid ? "alert" : "dim"}
        >
          {props.hint}
        </Text>
      </Show>
    </Stack>
  );
}
