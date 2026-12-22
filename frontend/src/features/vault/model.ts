/** Password vault feature data contracts. */

export interface VaultEntry {
  id: string;
  name: string;
  username: string;
  url: string;
  password: string;
}

export interface VaultState {
  /** Whether a vault exists at all. False ⇒ the operator is choosing a passphrase,
   *  not entering one — the backend distinguishes the two and the screen must too. */
  configured: boolean;
  locked: boolean;
}

/** The header badge; a vault that doesn't exist yet is neither locked nor a fault. */
export function vaultBadge(state: VaultState): {
  status: "idle" | "alert" | "nominal";
  label: string;
} {
  if (!state.configured) return { status: "idle", label: "Not set up" };
  return state.locked
    ? { status: "alert", label: "Locked" }
    : { status: "nominal", label: "Unlocked" };
}

/** What the operator types when adding a credential. */
export interface VaultEntryInput {
  name: string;
  username: string;
  url: string;
  password: string;
}
