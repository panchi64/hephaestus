import { createContext, useContext } from "solid-js";

/** What a step hands up to the screen that holds it. */
export interface StepSlot {
  /** The briefing goes to the one `TalosBriefing` the walkthrough keeps mounted, so text
   *  that stays the same across a re-render, a form opening, or a pick stays on screen
   *  instead of being revealed again. */
  setBriefing: (text: string) => void;
  /** Whether the step holds typed text that no save has taken. */
  setUnsaved: (unsaved: boolean) => void;
}

export const StepSlotContext = createContext<StepSlot>();

export function useStepSlot(): StepSlot {
  const slot = useContext(StepSlotContext);
  if (!slot) throw new Error("a walkthrough step rendered outside its screen");
  return slot;
}
