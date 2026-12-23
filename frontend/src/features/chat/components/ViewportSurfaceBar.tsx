import { createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Tooltip } from "~/ui";
import { plural } from "~/lib/format";
import { askingLabel, rosterCounts } from "../subagentRoster";
import type { ChatViewport } from "../useChatViewport";

/**
 * The way into the side panel: one button, and beside it a few words for what is going on
 * in there. Each signal is a door to its own tab and is drawn only while it is true, so at
 * rest the header holds the button alone.
 */
export function ViewportSurfaceBar(props: {
  viewport: ChatViewport;
}): JSX.Element {
  const vp = () => props.viewport;
  const agents = createMemo(() => rosterCounts(vp().subagents()));
  const busy = () => agents().working + agents().queued + agents().waiting;
  return (
    <Show when={vp().tabs().length > 0}>
      <Show when={vp().plan()?.status === "pending"}>
        <Button
          variant="ghost"
          leading="route"
          onClick={() => vp().toggleSurface("plan")}
        >
          Plan to review
        </Button>
      </Show>
      <Show when={busy() + agents().asking > 0}>
        <Button
          variant="ghost"
          leading="agents"
          onClick={() => vp().toggleSurface("agents")}
        >
          {busy() > 0 ? plural(busy(), "sub-agent") : null}
          <Show when={agents().asking > 0}>
            <span class="text-warn">
              {busy() > 0 ? " · " : null}
              {askingLabel(agents().asking)}
            </span>
          </Show>
        </Button>
      </Show>
      <Show when={vp().unseenCount() > 0 && !vp().isOpen("view")}>
        <Button
          variant="ghost"
          leading="artifact"
          onClick={() => vp().showSurface("view")}
        >
          {vp().unseenCount()} new
        </Button>
      </Show>
      <Tooltip label="Side panel" side="bottom">
        <Button
          ref={(el) => vp().triggerRef(el)}
          variant="ghost"
          leading="panel-right"
          aria-label={vp().shown() ? "Close side panel" : "Open side panel"}
          aria-expanded={vp().shown() ? "true" : "false"}
          active={vp().shown()}
          onClick={vp().toggle}
        />
      </Tooltip>
    </Show>
  );
}
