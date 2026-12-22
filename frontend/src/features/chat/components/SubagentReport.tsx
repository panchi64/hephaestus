import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Collapse, Markdown, Text } from "~/ui";
import { useAgentDirectory } from "../agentDirectory";
import { subagentName } from "../data";
import { reportPreview } from "../markdownPreview";
import type { ChatMessage } from "../model";
import {
  ProcessRow,
  SchematicContext,
  Sep,
  createAdoptedOpen,
} from "./ProcessRow";

/**
 * A report or message from another agent, where the thread received it: one inbound row,
 * the mirror of the outbound launch and message rows, with the text one click away. It has
 * none of a turn's actions, since those act on what the operator said.
 */
export function SubagentReport(props: { message: ChatMessage }): JSX.Element {
  const { open, toggle } = createAdoptedOpen({});
  const directory = useAgentDirectory();
  const handle = () => props.message.author ?? props.message.reporter;
  const agent = () => directory?.find(handle());
  const name = (): string => {
    const who = agent();
    return who ? subagentName(who) : (handle() ?? "sub-agent");
  };
  return (
    <div class="my-1 w-full">
      {/* The schematic is what draws the framed inbound socket. */}
      <SchematicContext value={true}>
        <ProcessRow
          open={open()}
          onToggle={toggle}
          icon="agents"
          frame="in"
          label={props.message.author ? "Message" : "Report"}
          class="hover:bg-raised"
          trailing={
            <Show when={agent()}>
              {(who) => (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={`Open ${subagentName(who())}`}
                  onClick={() => directory?.open(who())}
                >
                  Open sub-agent
                </Button>
              )}
            </Show>
          }
        >
          <Sep />
          <Text
            variant="micro"
            tone="bright"
            class="max-w-2/5 shrink-0 truncate"
          >
            {name()}
          </Text>
          <Show when={reportPreview(props.message.content)}>
            {(line) => (
              <>
                <Sep />
                <Text variant="micro" tone="dim" class="min-w-0 truncate">
                  {line()}
                </Text>
              </>
            )}
          </Show>
        </ProcessRow>
      </SchematicContext>
      <Collapse open={open()}>
        <div class="px-2 py-1.5">
          <Markdown>{props.message.content}</Markdown>
        </div>
      </Collapse>
    </div>
  );
}
