import { createEffect, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Field,
  Input,
  Modal,
  Row,
  SavingFields,
  Stack,
  Textarea,
  Toggle,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { createSearchProvider, updateSearchProvider } from "../data";
import type { SearchProvider } from "../model";
import {
  BLANK_PROVIDER,
  parseProvider,
  providerForm,
  type ProviderForm,
} from "../providerForm";

/** Create or edit a search provider; the caller says whether it's open and on which. */
export function SearchProviderDialog(props: {
  open: boolean;
  /** The provider being edited, or `null` to add one. */
  provider: SearchProvider | null;
  onClose: () => void;
}): JSX.Element {
  const [seeded, setSeeded] = createSignal<ProviderForm>(BLANK_PROVIDER);
  const [form, setForm] = createSignal<ProviderForm>(BLANK_PROVIDER);
  const saves = createFormSave(() => props.open);

  createEffect(
    () => (props.open ? props.provider : undefined),
    (provider) => {
      if (provider === undefined) return;
      const next = provider ? providerForm(provider) : BLANK_PROVIDER;
      setSeeded(next);
      setForm(next);
    },
  );

  const set = <K extends keyof ProviderForm>(
    key: K,
    value: ProviderForm[K],
  ): void => {
    setForm((f) => ({ ...f, [key]: value }));
  };
  const changed = (): boolean =>
    (Object.keys(BLANK_PROVIDER) as (keyof ProviderForm)[]).some(
      (key) => form()[key] !== seeded()[key],
    );
  const dirty = (): boolean => props.open && changed();
  useUnsavedGuard(dirty);

  const savable = (): boolean =>
    form().name.trim() !== "" &&
    form().baseUrl.trim() !== "" &&
    !saves.saving() &&
    (!props.provider || changed());

  const save = async (): Promise<void> => {
    if (!savable()) return;
    const input = parseProvider(form());
    if (!input) {
      toast.error(
        'Advanced params must be a JSON object, e.g. {"language":"en"}.',
      );
      return;
    }
    const target = props.provider;
    const sent = saves.start();
    if (!sent) return;
    try {
      if (target) await updateSearchProvider(target.id, input);
      else await createSearchProvider(input);
      toast.success(
        target ? "Search provider updated" : "Search provider added",
      );
      if (sent.here()) props.onClose();
    } catch (err) {
      toast.error(`Couldn't save the search provider. ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title={props.provider ? "Edit search provider" : "Add search provider"}
      class="max-w-lg"
    >
      <Stack gap={3}>
        <SavingFields saving={saves.saving()}>
          <Input
            label="Name"
            value={form().name}
            onInput={(e) => set("name", e.currentTarget.value)}
            placeholder="e.g. searxng"
          />
          <Input
            label="Base URL"
            value={form().baseUrl}
            onInput={(e) => set("baseUrl", e.currentTarget.value)}
            placeholder="http://localhost:8080"
          />
          <Input
            label="Engines (optional, comma-separated)"
            value={form().engines}
            onInput={(e) => set("engines", e.currentTarget.value)}
            placeholder="google, duckduckgo"
            hint="Limit which SearXNG engines answer. Blank = the instance default."
          />
          <Input
            label={
              props.provider
                ? "API key (blank keeps the stored one)"
                : "API key (optional)"
            }
            type="password"
            value={form().apiKey}
            onInput={(e) => set("apiKey", e.currentTarget.value)}
            placeholder="••••••••"
            hint="Only for a guarded instance; most SearXNG setups need none."
          />
          <Textarea
            label="Advanced params (optional, JSON)"
            value={form().params}
            onInput={(e) => set("params", e.currentTarget.value)}
            placeholder={'{ "language": "en" }'}
            rows={3}
          />
          <Row gap={4} align="center" justify="between">
            <Field label="Enabled" orientation="row" value="" />
            <Toggle
              aria-label="Enabled"
              checked={form().enabled}
              onChange={(on) => set("enabled", on)}
            />
          </Row>
        </SavingFields>
        <div class="flex justify-end gap-2">
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button variant="primary" disabled={!savable()} onClick={save}>
            {saves.saving() ? "Saving…" : "Save"}
          </Button>
        </div>
      </Stack>
    </Modal>
  );
}
