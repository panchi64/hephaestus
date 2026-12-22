import { For, Show, createEffect, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Combobox,
  confirm,
  EmptyState,
  Modal,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { runStateSpec } from "~/lib/runState";
import {
  MessageItem,
  ParkDock,
  ViewportPanel,
  collectViewItems,
} from "~/features/chat";
import {
  decodeModelValue,
  encodeModelValue,
  modelPickerGroups,
} from "~/lib/stores/models";
import type { ComparePane } from "./data";

/** One column of the compare: a model picker and that model's transcript, rendered with
 *  the chat turn renderer. A pane is too narrow for a View beside it, so View is an
 *  overlay. */
export function ComparePaneView(props: {
  pane: ComparePane;
  label: string;
}): JSX.Element {
  const settings = useSettingsRoute();
  const stream = () => props.pane.stream;

  // Follows the stream only while the operator is at the bottom, so reading back holds.
  let scrollEl: HTMLDivElement | undefined;
  let pinned = true;
  const onScroll = () => {
    if (!scrollEl) return;
    const distance =
      scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight;
    pinned = distance < 80; // within 80px of the bottom counts as attached
  };
  const tick = createMemo(() => {
    const msgs = stream().messages;
    const last = msgs[msgs.length - 1];
    let n = msgs.length + (last?.content?.length ?? 0);
    for (const b of last?.blocks ?? []) {
      if (b.kind === "thinking" || b.kind === "text") n += b.text.length;
      else n += 1;
    }
    return n;
  });
  createEffect(
    () => tick(),
    () => {
      if (!pinned) return;
      queueMicrotask(() => {
        if (scrollEl) scrollEl.scrollTop = scrollEl.scrollHeight;
      });
    },
  );
  // A new turn re-attaches the follow, so a just-sent answer is tracked even if
  // the operator had scrolled up during the previous one.
  let wasSending = false;
  createEffect(
    () => stream().sending(),
    (isSending) => {
      if (isSending && !wasSending) pinned = true;
      wasSending = isSending;
    },
  );

  const value = () => {
    const sel = props.pane.selection();
    return sel ? encodeModelValue(sel) : "";
  };

  const viewItems = createMemo(() =>
    collectViewItems(stream().messages, stream().snapshots()),
  );
  const [openKey, setOpenKey] = createSignal<string | null>(null);
  const [tab, setTab] = createSignal<"preview" | "code">("preview");
  const [fontStep, setFontStep] = createSignal(0);
  const [softWrap, setSoftWrap] = createSignal(false);
  // The panel's "fullscreen" control widens the dialog.
  const [wide, setWide] = createSignal(false);

  const deleteMessage = async (id: string): Promise<void> => {
    // The page can move on while the question is open.
    const target = stream();
    const agreed = await confirm({
      title: "Delete this message?",
      detail: "This removes it and everything after it.",
      confirmLabel: "Delete",
      tone: "alert",
    });
    // `removeMessage` reports its own failure and resolves false.
    if (agreed && (await target.removeMessage(id)))
      toast.success("Message deleted");
  };

  return (
    <div class="flex min-h-0 min-w-0 flex-1 flex-col border border-line bg-surface">
      <header class="flex items-center justify-between gap-2 p-2">
        <div class="flex min-w-0 items-center gap-2">
          <Text variant="label" tone="dim">
            {props.label}
          </Text>
          <Combobox
            groups={modelPickerGroups()}
            value={value()}
            onChange={(v) => props.pane.setSelection(decodeModelValue(v))}
            leading="cpu"
            placeholder="No model"
            searchPlaceholder="Search models…"
            emptyHint="No models. Add an endpoint first."
            emptyAction={{
              label: "Open Settings → Models",
              onClick: () => settings.show("models"),
            }}
            aria-label={`Model for ${props.label}`}
          />
        </div>
        <StatusFlag
          status={stream().sending() ? "info" : "idle"}
          dot={stream().sending()}
          pulse={stream().sending()}
        >
          {stream().sending() ? runStateSpec("running").word : "Idle"}
        </StatusFlag>
      </header>

      <div
        ref={scrollEl}
        onScroll={onScroll}
        class="scrollbar-thin min-h-0 flex-1 overflow-y-auto"
      >
        <Show
          when={stream().messages.length}
          fallback={
            <EmptyState
              icon="compare"
              message="No response yet"
              hint="Send a message below to compare this model."
            />
          }
        >
          <For each={stream().messages}>
            {(message) => (
              <MessageItem
                message={message}
                onResolveHostCommands={stream().resolveHostCommands}
                onOpenInView={setOpenKey}
                viewItems={viewItems}
                onReattach={() => {
                  if (message.runId)
                    void stream().reattachRun(message.runId, {
                      fromSeq: stream().lastSeq(),
                    });
                }}
                onRegenerate={() => void stream().regenerate(message.id)}
                onEditMessage={(id, text) => stream().edit(id, text)}
                onSwitchVersion={(id, i) => void stream().switchVersion(id, i)}
                onTogglePin={() => void stream().toggleMessagePin(message.id)}
                onRewind={() => void stream().rewind(message.id)}
                onDelete={() => deleteMessage(message.id)}
              />
            )}
          </For>
        </Show>
      </div>

      {/* A park is answered only in a dock, so each pane needs its own or it waits forever. */}
      <Show when={stream().park()}>
        {(park) => (
          <div class="shrink-0 px-2 pb-2">
            <ParkDock
              park={park()}
              draft={stream().parkDraft()}
              onDraft={stream().patchParkDraft}
              onStop={() => void stream().cancel()}
              onSubmit={(settlement) =>
                stream().resolvePark(park().messageId, settlement)
              }
            />
          </div>
        )}
      </Show>

      <Modal
        open={openKey() !== null}
        onClose={() => setOpenKey(null)}
        dirty={false}
        title={`${props.label} view`}
        class={wide() ? "max-w-[95vw]" : "max-w-4xl"}
      >
        <div class="h-[70vh] min-h-0">
          <ViewportPanel
            items={viewItems()}
            selectedKey={openKey()}
            onSelect={setOpenKey}
            activeTab={tab()}
            onSelectTab={setTab}
            fontStep={fontStep()}
            onFontStep={setFontStep}
            softWrap={softWrap()}
            onToggleWrap={() => setSoftWrap((on) => !on)}
            fullscreen={wide()}
            onToggleFullscreen={() => setWide((on) => !on)}
          />
        </div>
      </Modal>
    </div>
  );
}
