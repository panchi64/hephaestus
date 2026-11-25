/** Every keyboard shortcut the app answers, as the operator reads them in
 *  Settings → Keyboard. The bindings themselves live with the surfaces that own them
 *  (`useKeymap` callers and the composer's key handler); a binding added there needs
 *  its row here. */

export interface Shortcut {
  /** Keys pressed together, in order. `mod` prints as ⌘ on macOS and Ctrl elsewhere. */
  keys: string[];
  action: string;
}

export interface ShortcutGroup {
  label: string;
  /** Where the group's keys apply, when that is not everywhere. */
  scope?: string;
  shortcuts: Shortcut[];
}

export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    label: "Anywhere",
    shortcuts: [
      { keys: ["mod", "shift", "O"], action: "New thread" },
      { keys: ["mod", "alt", "↑"], action: "Open the thread above" },
      { keys: ["mod", "alt", "↓"], action: "Open the thread below" },
      { keys: ["/"], action: "Search threads" },
      { keys: ["mod", "B"], action: "Fold or unfold the rail" },
      { keys: ["?"], action: "Show this list" },
    ],
  },
  {
    label: "Composer",
    shortcuts: [
      { keys: ["mod", "↵"], action: "Send, or queue while a run is live" },
      { keys: ["↵"], action: "New line" },
      { keys: ["esc"], action: "Stop the run, or cancel a held send" },
      { keys: ["shift", "tab"], action: "Cycle the permission level" },
      { keys: ["↑"], action: "Edit the newest queued message (empty field)" },
      { keys: ["/"], action: "Commands" },
      { keys: ["@"], action: "Reference a file" },
    ],
  },
  {
    label: "Asks",
    scope: "While a run waits on you",
    shortcuts: [
      { keys: ["Y"], action: "Approve a single pending approval" },
      { keys: ["N"], action: "Deny it" },
      { keys: ["1–9"], action: "Pick an answer" },
      { keys: ["↑ ↓"], action: "Move the pick" },
      { keys: ["↵"], action: "Submit the answer" },
    ],
  },
  {
    label: "Side panel",
    scope: "The single keys apply while the panel has focus",
    shortcuts: [
      { keys: ["mod", "shift", "V"], action: "Show or hide the panel" },
      {
        keys: ["mod", "shift", "U"],
        action: "Move focus between the panel and the transcript",
      },
      { keys: ["1–9"], action: "Toggle a surface" },
      { keys: ["F"], action: "Full screen" },
      { keys: ["shift", "W"], action: "Close the focused surface" },
      { keys: ["D"], action: "Download what is shown" },
      { keys: ["P"], action: "Switch a view between preview and code" },
      { keys: ["[ ]"], action: "Page a view's versions" },
      {
        keys: ["esc"],
        action: "Leave full screen, or return to the transcript",
      },
    ],
  },
];

const MAC_GLYPH: Record<string, string> = {
  mod: "⌘",
  shift: "⇧",
  alt: "⌥",
};
const OTHER_WORD: Record<string, string> = {
  mod: "Ctrl",
  shift: "Shift",
  alt: "Alt",
};

/** A chord as it is printed: `⌘⇧O` on macOS, `Ctrl+Shift+O` elsewhere. */
export function formatChord(keys: string[], mac: boolean): string {
  return mac
    ? keys.map((k) => MAC_GLYPH[k] ?? k).join("")
    : keys.map((k) => OTHER_WORD[k] ?? k).join("+");
}
