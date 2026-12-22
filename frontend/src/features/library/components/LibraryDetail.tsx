import { createSignal, For, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Icon,
  Menu,
  Panel,
  Row,
  Stack,
  Tabs,
  Text,
  Toggle,
  Tooltip,
  discardThen,
  useUnsavedGuard,
  type IconName,
  type MenuItem,
} from "~/ui";
import {
  createLibraryEdits,
  type LibraryEditSource,
} from "../createLibraryEdits";
import {
  LibraryFileBrowser,
  type LibraryFileSource,
  type ViewMode,
} from "./LibraryFileBrowser";

export interface LibraryProperty {
  label: string;
  value: JSX.Element;
}

/** Unsaved edits, for a History tab that would overwrite them. */
export interface UnsavedEdits {
  dirty: () => boolean;
  discard: () => void;
}

export interface LibraryDetailProps extends LibraryEditSource {
  backLabel: string;
  onBack: () => void;
  icon: IconName;
  name: string;
  flags: JSX.Element;
  meta: string;
  onExport: () => void;
  published: boolean;
  /** Item-specific buttons beside Export, for lifecycles a toggle cannot say. */
  actions?: JSX.Element;
  /** Absent where the item cannot be published (read-only). */
  onTogglePublished?: () => void;
  /** Present for items that can be pinned; the toggle only applies while published. */
  pinned?: boolean;
  onTogglePinned?: () => void;
  pinHint?: string;
  canEdit: boolean;
  startEditing?: boolean;
  menuItems: MenuItem[];
  description?: string;
  /** The Overview's key/value list; may offer inputs while editing. */
  properties?: (editing: boolean) => LibraryProperty[];
  /** Replaces the Overview's description and properties. */
  overview?: JSX.Element;
  /** Shown above the file browser on the Contents tab. */
  contentsHeader?: JSX.Element;
  /** Tabs after History. */
  extraTabs?: { value: string; label: string; content: JSX.Element }[];
  files: LibraryFileSource[];
  /** Unsaved edits that Save doesn't write, such as a typed secret; Back asks first. */
  unsaved?: boolean;
  /** Version history; adds a History tab when present. */
  history?: (edits: UnsavedEdits) => JSX.Element;
}

/** The read view both Skills and Agents open to: back link, a header with the
 *  item's name, state and actions, and Overview / Contents tabs. Edit does not
 *  navigate: it turns the Contents pane into an editor in place, and the
 *  header's Export / publish / Edit are replaced by Cancel and Save. */
export function LibraryDetail(props: LibraryDetailProps): JSX.Element {
  const [tab, setTab] = createSignal("overview");
  // The Preview/Source choice, which only lasts as long as one edit or read.
  const [picked, setPicked] = createSignal<ViewMode | null>(null);
  const edit = createLibraryEdits(props);
  const mode = (): ViewMode =>
    picked() ?? (edit.editing() ? "source" : "preview");
  const leave = useUnsavedGuard(() => edit.dirty() || Boolean(props.unsaved));

  function startEdit(): void {
    setPicked(null);
    edit.start();
  }
  onSettled(() => {
    if (!props.startEditing || !props.canEdit) return;
    startEdit();
    setTab("contents");
  });

  function cancel(): void {
    setPicked(null);
    edit.cancel();
  }

  async function save(): Promise<void> {
    if (await edit.save()) setPicked(null);
  }

  const unsaved: UnsavedEdits = {
    dirty: edit.dirty,
    discard: () => {
      setPicked(null);
      edit.discard();
    },
  };

  return (
    <Stack gap={4}>
      <Button
        variant="ghost"
        size="sm"
        leading="chevron-left"
        onClick={() => void leave(props.onBack)}
        class="self-start"
      >
        {props.backLabel}
      </Button>

      <header class="flex flex-wrap items-start justify-between gap-3">
        <Row gap={3} align="center">
          <span class="flex size-10 shrink-0 items-center justify-center border border-line bg-surface text-dim">
            <Icon name={props.icon} size={20} />
          </span>
          <Stack gap={1}>
            <Row gap={2} align="center" wrap>
              <Text variant="readout" tone="bright">
                {props.name}
              </Text>
              {props.flags}
              <Show when={edit.editing()}>
                <Text variant="micro" tone="dim">
                  EDITING
                </Text>
              </Show>
            </Row>
            <Text variant="micro" tone="dim">
              {props.meta}
            </Text>
          </Stack>
        </Row>

        <Row gap={2} align="center">
          <Show
            when={edit.editing()}
            fallback={
              <>
                <Button
                  variant="default"
                  size="sm"
                  leading="download"
                  onClick={props.onExport}
                >
                  Export
                </Button>
                {props.actions}
                <Show when={props.onTogglePublished}>
                  <Toggle
                    label="Published"
                    checked={props.published}
                    onChange={() => props.onTogglePublished?.()}
                  />
                </Show>
                <Show when={props.onTogglePinned}>
                  <Tooltip label={props.pinHint ?? ""} side="bottom">
                    <Toggle
                      label="Pin to brief"
                      checked={props.pinned}
                      disabled={!props.published}
                      onChange={() => props.onTogglePinned?.()}
                    />
                  </Tooltip>
                </Show>
                <Show when={props.canEdit}>
                  <Button
                    variant="default"
                    size="sm"
                    leading="edit"
                    onClick={startEdit}
                  >
                    Edit
                  </Button>
                </Show>
                <Show when={props.menuItems.length}>
                  <Menu
                    trigger={
                      <span
                        aria-label="More actions"
                        class="flex size-8 items-center justify-center border border-line text-dim hover:bg-raised hover:text-bright"
                      >
                        <Icon name="more" size={16} />
                      </span>
                    }
                    items={props.menuItems}
                  />
                </Show>
              </>
            }
          >
            <Button
              variant="ghost"
              size="sm"
              onClick={() => void discardThen(edit.dirty(), cancel)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              leading="check"
              disabled={!edit.dirty() || edit.busy()}
              onClick={() => void save()}
            >
              Save
            </Button>
          </Show>
        </Row>
      </header>

      {/* Above the tabs: what Save writes is edited on more than one of them. */}
      <Show when={edit.error()}>
        {(message) => (
          <div role="alert" class="bg-surface px-3 py-2">
            <Text variant="micro" tone="alert">
              {message()}
            </Text>
          </div>
        )}
      </Show>

      <Tabs
        items={[
          { value: "overview", label: "Overview" },
          { value: "contents", label: `Contents · ${props.files.length}` },
          ...(props.history ? [{ value: "history", label: "History" }] : []),
          ...(props.extraTabs ?? []).map(({ value, label }) => ({
            value,
            label,
          })),
        ]}
        value={tab()}
        onChange={setTab}
      />

      <For each={props.extraTabs}>
        {(t) => <Show when={tab() === t.value}>{t.content}</Show>}
      </For>

      <Show when={tab() === "history"}>{props.history?.(unsaved)}</Show>

      <Show when={tab() === "overview"}>
        <Show
          when={props.overview}
          fallback={
            <Stack gap={4}>
              <Panel label="Description">
                <Text variant="body">{props.description}</Text>
              </Panel>
              <Panel label="Properties">
                <Stack gap={2}>
                  <For each={props.properties?.(edit.editing())}>
                    {(p) => (
                      <div class="grid grid-cols-[10rem_minmax(0,1fr)] items-baseline gap-3">
                        <Text variant="meta" tone="dim">
                          {p.label}
                        </Text>
                        <div class="min-w-0 break-words font-mono text-code text-bright">
                          {p.value}
                        </div>
                      </div>
                    )}
                  </For>
                </Stack>
              </Panel>
            </Stack>
          }
        >
          {props.overview}
        </Show>
      </Show>

      <Show when={tab() === "contents"}>
        {props.contentsHeader}
        <LibraryFileBrowser
          files={props.files}
          mode={mode()}
          onMode={setPicked}
          editing={edit.editing()}
          drafts={edit.drafts}
          onDraft={edit.onDraft}
          onLoaded={edit.onLoaded}
          version={edit.version()}
          onDeleteFile={
            props.onDeleteFile ? (p) => void edit.deleteFile(p) : undefined
          }
          onAddFile={props.onAddFile ? edit.addFile : undefined}
        />
      </Show>
    </Stack>
  );
}
