import type { ApprovalCautions } from "./model";

/** Whether an approval may offer a standing grant. A once-only call always asks, so it
 *  may not. */
export const offersGrant = (cautions: ApprovalCautions): boolean =>
  !cautions.guard;

export interface CautionLine {
  /** The mono word that names the caution. */
  label: string;
  /** The backend's own sentence. */
  reason: string;
}

/** The lines an approval card prints for what sets it apart. */
export function cautionLines(cautions: ApprovalCautions): CautionLine[] {
  return cautions.guard
    ? [{ label: "Always asks", reason: cautions.guard }]
    : [];
}
