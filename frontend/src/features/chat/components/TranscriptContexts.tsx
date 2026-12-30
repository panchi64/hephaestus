import type { Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import type { ToolImage } from "../model";
import { ScreenshotContext } from "../screenshots";
import { TurnLockContext } from "../turnLock";
import { WorkPlacementContext, type WorkPlacement } from "../workPlacement";

/** What every turn in the transcript reads from its conversation: whether a turn is
 *  live, the screenshots an answer may embed, and where its work is drawn. */
export function TranscriptContexts(props: {
  sending: Accessor<boolean>;
  screenshots: Accessor<Map<string, ToolImage>>;
  workPlacement: Accessor<WorkPlacement>;
  children: JSX.Element;
}): JSX.Element {
  const sending = () => props.sending();
  const screenshots = () => props.screenshots();
  const workPlacement = () => props.workPlacement();
  return (
    <TurnLockContext value={sending}>
      <ScreenshotContext value={screenshots}>
        <WorkPlacementContext value={workPlacement}>
          {props.children}
        </WorkPlacementContext>
      </ScreenshotContext>
    </TurnLockContext>
  );
}
