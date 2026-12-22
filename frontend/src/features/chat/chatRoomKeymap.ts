/**
 * The chat room's keyboard bindings.
 *
 * The single-letter ones fire only while focus is inside the side panel, so the transcript
 * and the composer keep every unmodified key for typing. `mod+shift+u` swings between the
 * panel and the transcript. Paging versions and flipping preview/code also need the View
 * to be the focused one of two views on screen.
 *
 * Esc is yielded to any other open dialog, which handles it itself. The panel's own sheet
 * marks itself `data-view-sheet` so it isn't counted as one.
 */

import { useKeymap, type KeyBinding } from "~/lib/keymap";
import { triggerDownload } from "./viewport/downloadRegistry";
import { SURFACE_IDS } from "./viewport/surfaces";
import type { ChatViewport } from "./useChatViewport";

export interface ChatRoomKeymapDeps {
  viewport: ChatViewport;
  /** Move focus to the transcript's scroll container, if it is mounted. */
  focusTranscript: () => void;
  /** Stage a new conversation — the one binding that is not the viewport's. */
  startNew: () => void;
  /** Whether the composer is offering Stop for a run of this thread. */
  canStop: () => boolean;
  stop: () => void;
}

export function registerChatRoomKeymap(deps: ChatRoomKeymapDeps): void {
  const { viewport } = deps;
  const otherDialogOpen = () =>
    document.querySelector(
      '[role="dialog"][aria-modal="true"]:not([data-view-sheet])',
    ) !== null;

  /** While the panel has focus at all. */
  const inPanel = viewport.hasFocus;
  /** While the View in particular is the pane being worked in. */
  const inView = () =>
    viewport.hasFocus() && viewport.focusedSurface() === "view";

  /** `1`…`9` select the nth tab on screen. */
  const digitBindings = (): KeyBinding[] =>
    SURFACE_IDS.slice(0, 9).map((_, i) => ({
      combo: String(i + 1),
      when: inPanel,
      run: () => {
        const id = viewport.tabs()[i];
        if (id) viewport.showSurface(id);
      },
    }));

  useKeymap(() => [
    // ⌘/Ctrl+Shift+O starts a new conversation from anywhere, even mid-thread.
    { combo: "mod+shift+o", run: deps.startNew },
    { combo: "mod+shift+v", run: viewport.toggle },
    {
      combo: "mod+shift+u",
      when: () => viewport.shown(),
      run: () => {
        if (viewport.hasFocus()) deps.focusTranscript();
        else viewport.focusPanel();
      },
    },
    {
      combo: "p",
      when: inView,
      run: () =>
        viewport.requestTab(
          viewport.viewState().activeTab === "preview" ? "code" : "preview",
        ),
    },
    { combo: "[", when: inView, run: viewport.pinPrev },
    { combo: "]", when: inView, run: viewport.pinNext },
    {
      combo: "f",
      when: inPanel,
      run: viewport.toggleFullscreen,
    },
    {
      // `shift+w`, not bare `w`: it sits beside `mod+w`, and a mistyped modifier on
      // a close is the one mistype worth making harder.
      combo: "shift+w",
      when: inPanel,
      run: () => {
        if (viewport.visible()?.below) {
          viewport.closeBelow();
          viewport.focusPanel();
        } else if (viewport.sheetOpen()) viewport.closeSheet();
        else {
          viewport.close();
          viewport.focusTrigger();
        }
      },
    },
    { combo: "d", when: inPanel, run: triggerDownload },
    ...digitBindings(),
    {
      combo: "escape",
      when: () => viewport.hasFocus() && !otherDialogOpen(),
      run: () => {
        if (viewport.sheetOpen()) viewport.closeSheet();
        else deps.focusTranscript();
      },
    },
    {
      // The composer handles its own Esc. This is for focus anywhere else on the page, such
      // as nowhere, once the menu that regenerated a message has gone with it.
      combo: "escape",
      when: () => !viewport.hasFocus() && deps.canStop(),
      run: deps.stop,
    },
  ]);
}
