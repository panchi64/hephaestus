/** The modifier the app's shortcuts take on this machine (`lib/keymap.ts`'s `mod`), as a field
 *  of a `KeyboardEvent` built in page source. */
export const MOD =
  process.platform === "darwin" ? "metaKey: true" : "ctrlKey: true";
