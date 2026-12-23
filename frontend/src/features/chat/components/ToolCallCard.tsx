import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  CodeBlock,
  Collapse,
  DiffView,
  Icon,
  REVEAL_BASE,
  StatusFlag,
  Text,
  copyToClipboard,
  cx,
} from "~/ui";
import { compactCount } from "~/lib/format";
import { useAgentDirectory } from "../agentDirectory";
import { subagentName } from "../data";
import { isLiveStatus, type ContentPart, type ToolInvocation } from "../model";
import { preparingPhrase, toolEntry } from "../toolPresentation";
import { Branch } from "./Branch";
import { CommandBoundary, FenceNote } from "./CommandBoundary";
import { EnvelopeRow } from "./EnvelopeRow";
import { ProcessRow, Sep, createAdoptedOpen } from "./ProcessRow";
import { ToolScreenshots } from "./ToolScreenshots";

/** The glyph carries the call's state as well as its kind. */
const iconTone: Record<ToolInvocation["status"], string> = {
  preparing: "text-info",
  running: "text-info",
  ok: "text-mark",
  error: "text-alert",
};

/** A call's typed parts in order: plain text inline, wrapped text as its own row. */
function ResultParts(props: { parts: ContentPart[] | undefined }): JSX.Element {
  return (
    <For each={props.parts}>
      {(part) => (
        <Show
          when={part.kind !== "text"}
          fallback={
            <Text
              variant="micro"
              tone="dim"
              class="whitespace-pre-wrap break-words"
            >
              {part.text}
            </Text>
          }
        >
          <EnvelopeRow variant="part" part={part} scope="tool" />
        </Show>
      )}
    </For>
  );
}

/** One tool call: `glyph · Label · what it was about · what came back`, with the registry
 *  name and every argument in the open card. Only a failure gets a word.
 *
 *  `open` puts the disclosure under expand-all/collapse-all; undefined leaves it to the
 *  card, which opens itself on a platform error.
 *
 *  The calls a `run_code` script made list under its row as this same card
 *  (`variant="nested"`), outside the disclosure: what a script did is the point of it. */
export function ToolCallCard(props: {
  tool: ToolInvocation;
  open?: boolean;
  variant?: "card" | "nested";
}): JSX.Element {
  const nested = (): boolean => props.variant === "nested";
  // Only a platform failure opens itself; ordinary failures are routine and stay shut.
  const { open, toggle } = createAdoptedOpen(
    props,
    () => props.tool.status === "error" && !!props.tool.platform,
  );
  const shown = createMemo(() => toolEntry(props.tool.name));
  const directory = useAgentDirectory();
  const agent = () => directory?.find(props.tool.agent);
  const preparing = (): boolean => props.tool.status === "preparing";
  const argsSize = (): string | undefined => {
    const n = props.tool.argsChars;
    return !n ? undefined : `${compactCount(n).toLowerCase()} chars`;
  };
  // The model's own reason first: it says what the call was for, which the argument
  // doesn't. A call about a sub-agent names the agent in place of its arguments.
  const detail = () =>
    props.tool.narration ??
    (agent() ? undefined : (props.tool.detail ?? props.tool.args));
  const detailTone = (): "dim" | "default" =>
    props.tool.narration ? "default" : "dim";
  // Copy the most useful payload available: result, else error, else the args.
  const copyTool = (e: MouseEvent): void => {
    e.stopPropagation();
    copyToClipboard(
      props.tool.result ??
        props.tool.error ??
        props.tool.script ??
        props.tool.args,
      "Tool result",
    );
  };
  return (
    <div
      /* Two group names: under one, hovering a script would reveal the copy button of
         every row nested in it. */
      class={nested() ? "group/nested" : "group/tool"}
    >
      <ProcessRow
        open={open()}
        onToggle={toggle}
        foldable={preparing() ? false : undefined}
        icon={shown().icon}
        iconClass={iconTone[props.tool.status]}
        frame={shown().frame}
        label={
          preparing() ? `${preparingPhrase(props.tool.name)}…` : shown().label
        }
        title={props.tool.name}
        class="hover:bg-raised"
        trailing={
          <>
            <Show when={props.tool.status === "error"}>
              <StatusFlag status={props.tool.revised ? "warn" : "alert"}>
                {props.tool.revised
                  ? "Changes requested"
                  : props.tool.denied
                    ? "Denied"
                    : props.tool.platform
                      ? "Platform error"
                      : "Failed"}
              </StatusFlag>
            </Show>
            {/* On screen only colour says a call is running, which a screen reader can't
                tell from the rows around it. */}
            <Show when={isLiveStatus(props.tool.status)}>
              <span class="sr-only">
                {preparing() ? "Preparing" : "Running"}
              </span>
            </Show>
            <Show when={agent()}>
              {(who) => (
                <button
                  type="button"
                  aria-label={`Open ${subagentName(who())}`}
                  onClick={() => directory?.open(who())}
                  class="text-dim hover:text-bright"
                >
                  <Icon name="agents" size={12} />
                </button>
              )}
            </Show>
            <button
              type="button"
              aria-label="Copy tool result"
              onClick={copyTool}
              class={cx(
                REVEAL_BASE,
                "text-dim hover:text-bright",
                nested()
                  ? "group-hover/nested:opacity-100"
                  : "group-hover/tool:opacity-100",
              )}
            >
              <Icon name="copy" size={12} />
            </button>
          </>
        }
      >
        <Show when={agent()}>
          {(who) => (
            <>
              <Sep />
              <Text variant="micro" tone="bright" class="min-w-0 truncate">
                {subagentName(who())}
              </Text>
            </>
          )}
        </Show>
        <Show when={preparing() && argsSize()}>
          {(size) => (
            <>
              <Sep />
              <Text variant="micro" tone="dim" class="shrink-0 tabular-nums">
                {size()}
              </Text>
            </>
          )}
        </Show>
        <Show when={!preparing() && detail()}>
          <Sep />
          <Text variant="micro" tone={detailTone()} class="min-w-0 truncate">
            {detail()}
          </Text>
        </Show>
        <Show when={props.tool.status === "ok" && props.tool.outcome}>
          <Sep />
          <Text variant="micro" tone="default" class="min-w-0 truncate">
            {props.tool.outcome}
          </Text>
        </Show>
      </ProcessRow>
      {/* Directly under the row, before any screenshot: the first branch reaches a fixed
          6px up to the socket's foot. */}
      <Show when={props.tool.children}>
        {(kids) => (
          <For each={kids()}>
            {(child, i) => (
              <Branch
                variant="nested"
                edge={{ first: i() === 0, last: i() === kids().length - 1 }}
                lit={isLiveStatus(child.status)}
              >
                <ToolCallCard tool={child} open={props.open} variant="nested" />
              </Branch>
            )}
          </For>
        )}
      </Show>
      <Show when={props.tool.images?.length ? props.tool.images : undefined}>
        {(images) => (
          <ToolScreenshots images={images()} toolName={props.tool.name} />
        )}
      </Show>
      <Collapse open={open()}>
        <div class="flex flex-col gap-1 px-2 py-2">
          {/* Capped, since `formatArgs` does not truncate. A file write's arguments are its
              diff restated, so they give way to it. */}
          <Show
            when={!props.tool.diff || !props.tool.name.startsWith("files_")}
          >
            <Text
              as="div"
              variant="micro"
              tone="dim"
              class="max-h-24 overflow-y-auto break-words whitespace-pre-wrap"
            >
              <span class="text-text">{props.tool.name}</span>
              {props.tool.args ? ` ${props.tool.args}` : ""}
            </Text>
          </Show>
          <Show when={props.tool.diff}>
            {(diff) => (
              <DiffView
                diff={diff()}
                layout="hunks"
                class="scrollbar-thin max-h-80 border border-line"
              />
            )}
          </Show>
          <Show when={props.tool.script}>
            {(script) => (
              <CodeBlock
                code={script()}
                lang="python"
                fontStep={-1}
                class="max-h-60 border border-line"
              />
            )}
          </Show>
          {/* A backgrounded command has no terminal, so only this row says where it ran. */}
          <Show when={props.tool.boundary}>
            {(boundary) => (
              <>
                <CommandBoundary command={boundary()} />
                <FenceNote command={boundary()} />
              </>
            )}
          </Show>
          <Show
            when={props.tool.status === "error" && props.tool.error}
            fallback={
              <Show
                when={props.tool.resultParts}
                fallback={
                  <Show when={props.tool.result}>
                    <Text
                      variant="micro"
                      tone="dim"
                      class="whitespace-pre-wrap break-words"
                    >
                      {props.tool.result}
                    </Text>
                  </Show>
                }
              >
                <ResultParts parts={props.tool.resultParts} />
              </Show>
            }
          >
            <Text
              variant="micro"
              tone="alert"
              class="whitespace-pre-wrap break-words"
            >
              {props.tool.error}
            </Text>
          </Show>
          <ResultParts parts={props.tool.operatorParts} />
          <Show
            when={
              props.tool.status === "error" &&
              !props.tool.error &&
              !props.tool.result
            }
          >
            <Text variant="caption" tone="alert">
              Tool failed with no additional detail.
            </Text>
          </Show>
        </div>
      </Collapse>
    </div>
  );
}
