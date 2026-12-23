import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { DEFAULT_EFFORT, effortOptions } from "~/lib/effort";
import {
  Disclosure,
  Field,
  Input,
  Row,
  Select,
  type SelectOption,
  Stack,
  Toggle,
} from "~/ui";
import { isBlankOrWhole } from "../model";

/** The endpoint form's field state. Held by the parent so this stays a pure
 *  presentation control: it renders fields and relays changes, it owns no state
 *  and makes no decision. */
export interface EndpointFormValues {
  name: string;
  baseUrl: string;
  /** The provider adapter id (from `GET /models/providers`). */
  provider: string;
  model: string;
  apiKey: string;
  contextWindow: string;
  maxConcurrentRuns: string;
  nativeTools: boolean;
  vision: boolean;
  thinking: boolean;
  /** "" is the adapter's default. */
  effort: string;
}

export interface EndpointFormProps {
  values: EndpointFormValues;
  onChange: <K extends keyof EndpointFormValues>(
    key: K,
    value: EndpointFormValues[K],
  ) => void;
  /** Edit mode relabels the key field (blank = leave the stored key unchanged). */
  editing?: boolean;
  /** The provider choices (from `GET /models/providers`). Omitted ⇒ no provider
   *  select is rendered. */
  providerOptions?: SelectOption[];
  /** The chosen provider's key hint (e.g. "sk-ant-…"), shown on the key field. */
  keyHint?: string;
  /** The chosen provider can't be reached without a key. */
  requiresKey?: boolean;
  /** The chosen provider reads an effort level, so the form offers one in place of
   *  the Thinking toggle. */
  usesEffort?: boolean;
  /** Show only Base URL and API key; the rest sits under a closed "Advanced". */
  essentials?: boolean;
}

/** The create/edit endpoint field set — name, how it is reached, and what it can do. */
export function EndpointForm(props: EndpointFormProps): JSX.Element {
  const v = () => props.values;

  const name = () => (
    <Input
      label="Name"
      value={v().name}
      onInput={(e) => props.onChange("name", e.currentTarget.value)}
      placeholder="e.g. local-qwen"
    />
  );

  const provider = () => (
    <Show when={props.providerOptions}>
      {(options) => (
        <Select
          label="Provider"
          value={v().provider}
          options={options()}
          onChange={(id) => props.onChange("provider", id)}
          hint="How Hephaestus talks to this endpoint. Presets prefill the base URL."
        />
      )}
    </Show>
  );

  const baseUrl = () => (
    <Input
      label="Base URL"
      value={v().baseUrl}
      onInput={(e) => props.onChange("baseUrl", e.currentTarget.value)}
      placeholder="http://localhost:1234/v1"
    />
  );

  const model = () => (
    <Input
      label="Default model (optional)"
      value={v().model}
      onInput={(e) => props.onChange("model", e.currentTarget.value)}
      placeholder="qwen2.5-coder:32b"
      hint="Models are discovered from the endpoint and picked in the composer. Set a default only as a fallback for endpoints without a models API."
    />
  );

  const apiKey = () => (
    <Input
      label={
        props.editing
          ? "API key (blank keeps the stored one)"
          : props.requiresKey
            ? "API key"
            : "API key (optional)"
      }
      type="password"
      value={v().apiKey}
      onInput={(e) => props.onChange("apiKey", e.currentTarget.value)}
      placeholder={props.keyHint ?? "••••••••"}
    />
  );

  const capabilities = () => (
    <>
      <Input
        label="Context window (optional)"
        value={v().contextWindow}
        onInput={(e) => props.onChange("contextWindow", e.currentTarget.value)}
        placeholder="32768"
        inputmode="numeric"
        invalid={!isBlankOrWhole(v().contextWindow)}
        hint={
          isBlankOrWhole(v().contextWindow)
            ? undefined
            : "Enter a whole number of tokens, like 32768."
        }
      />
      <Input
        label="Concurrent runs"
        value={v().maxConcurrentRuns}
        onInput={(e) =>
          props.onChange("maxConcurrentRuns", e.currentTarget.value)
        }
        placeholder="auto"
        inputmode="numeric"
        invalid={!isBlankOrWhole(v().maxConcurrentRuns)}
        hint={
          isBlankOrWhole(v().maxConcurrentRuns)
            ? "How many runs may use this endpoint at once; others wait in line. Empty uses the server's slot count when it reports one, otherwise no limit."
            : "Enter a whole number (1 or more), or leave it empty."
        }
      />
      <Row gap={4} align="center" justify="between">
        <Field label="Native tools" orientation="row" value="" />
        <Toggle
          aria-label="Native tools"
          checked={v().nativeTools}
          onChange={(c) => props.onChange("nativeTools", c)}
        />
      </Row>
      <Row gap={4} align="center" justify="between">
        <Field label="Vision" orientation="row" value="" />
        <Toggle
          aria-label="Vision"
          checked={v().vision}
          onChange={(c) => props.onChange("vision", c)}
        />
      </Row>
      <Show
        when={props.usesEffort}
        fallback={
          <Row gap={4} align="center" justify="between">
            <Field label="Thinking" orientation="row" value="" />
            <Toggle
              aria-label="Thinking"
              checked={v().thinking}
              onChange={(c) => props.onChange("thinking", c)}
            />
          </Row>
        }
      >
        <Select
          label="Effort"
          value={v().effort}
          options={effortOptions(DEFAULT_EFFORT)}
          onChange={(level) => props.onChange("effort", level)}
          hint="How hard the model thinks in threads; a thread can pick its own in the composer. Background work always runs at medium."
        />
      </Show>
    </>
  );

  return (
    <Show
      when={props.essentials}
      fallback={
        <Stack gap={3}>
          {name()}
          {provider()}
          {baseUrl()}
          {model()}
          {apiKey()}
          {capabilities()}
        </Stack>
      }
    >
      <Stack gap={3}>
        {baseUrl()}
        {apiKey()}
        <Disclosure label="Advanced">
          <Stack gap={3}>
            {name()}
            {model()}
            {capabilities()}
          </Stack>
        </Disclosure>
      </Stack>
    </Show>
  );
}
