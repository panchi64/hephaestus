import type { Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import type { ToolImage } from "../model";
import { ScreenshotContext } from "../screenshots";
import { TurnLockContext } from "../turnLock";

/** What every turn in the transcript reads from its conversation: whether a turn is
 *  live, and the screenshots an answer may embed. */
export function TranscriptContexts(props: {
  sending: Accessor<boolean>;
  screenshots: Accessor<Map<string, ToolImage>>;
  children: JSX.Element;
}): JSX.Element {
  const sending = () => props.sending();
  const screenshots = () => props.screenshots();
  return (
    <TurnLockContext value={sending}>
      <ScreenshotContext value={screenshots}>
        {props.children}
      </ScreenshotContext>
    </TurnLockContext>
  );
}
