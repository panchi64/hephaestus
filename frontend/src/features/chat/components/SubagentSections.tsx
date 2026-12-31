import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Disclosure,
  EmptyState,
  Markdown,
  Resource,
  Text,
  type TextTone,
} from "~/ui";
import { plural } from "~/lib/format";
import {
  fetchAgentChanges,
  type ReportFindings,
  type ReportSource,
  type Subagent,
} from "../data";
import { ChangedFiles } from "./ChangedFiles";
import { createOpenFiles } from "./ChangeFileRow";
import { SurfaceBody, SurfaceSection } from "./surfaceChrome";

const CONFIDENCE: Record<string, TextTone> = {
  high: "nominal",
  medium: "default",
  low: "warn",
};

const DEPTH: Record<string, TextTone> = {
  deep: "nominal",
  adequate: "default",
  thin: "warn",
  none: "alert",
};

/** What a sub-agent handed back: its report, the same as data where it wrote any, and the
 *  reports this one replaced. */
export function SubagentReports(props: { agent: Subagent }): JSX.Element {
  return (
    <div class="flex flex-col gap-3">
      <Show when={props.agent.endedAt && props.agent.summary}>
        {(report) => <Markdown dense>{report()}</Markdown>}
      </Show>
      <Show when={props.agent.findings}>
        {(findings) => <Findings of={findings()} />}
      </Show>
      <For each={props.agent.earlierReports} keyed={false}>
        {(report, i) => (
          <Disclosure label={i === 0 ? "Earlier report" : "Before that"}>
            <Markdown dense>{report()}</Markdown>
          </Disclosure>
        )}
      </For>
    </div>
  );
}

function Findings(props: { of: ReportFindings }): JSX.Element {
  return (
    <>
      <Show when={props.of.findings.length > 0}>
        <SurfaceSection label="Findings" count={props.of.findings.length}>
          <ul class="flex flex-col divide-y divide-line border border-line">
            <For each={props.of.findings} keyed={false}>
              {(finding) => (
                <li class="flex flex-col gap-0.5 px-2 py-1.5">
                  <Text variant="body">{finding().statement}</Text>
                  <span class="flex flex-wrap items-baseline gap-x-2">
                    <Text
                      variant="micro"
                      tone={CONFIDENCE[finding().confidence]}
                    >
                      {finding().confidence} confidence
                    </Text>
                    <Sources of={finding().sources} />
                  </span>
                </li>
              )}
            </For>
          </ul>
        </SurfaceSection>
      </Show>
      <Show when={props.of.conflicts.length > 0}>
        <SurfaceSection
          label="Sources disagree"
          count={props.of.conflicts.length}
        >
          <For each={props.of.conflicts} keyed={false}>
            {(conflict) => (
              <div class="flex flex-col gap-1 border border-line px-2 py-1.5">
                <Text variant="body" tone="bright">
                  {conflict().question}
                </Text>
                <For each={conflict().positions} keyed={false}>
                  {(position) => (
                    <span class="flex flex-wrap items-baseline gap-x-2">
                      <Text variant="body">{position().claim}</Text>
                      <Sources of={position().sources} />
                    </span>
                  )}
                </For>
                <Show when={conflict().assessment}>
                  {(assessment) => (
                    <Text variant="micro" tone="dim">
                      {assessment()}
                    </Text>
                  )}
                </Show>
              </div>
            )}
          </For>
        </SurfaceSection>
      </Show>
      <Show when={props.of.coverage.length > 0}>
        <SurfaceSection label="Coverage" count={props.of.coverage.length}>
          <ul class="flex flex-col divide-y divide-line border border-line">
            <For each={props.of.coverage} keyed={false}>
              {(topic) => (
                <li class="flex flex-col gap-0.5 px-2 py-1.5">
                  <span class="flex items-baseline gap-2">
                    <Text variant="body" class="min-w-0 truncate">
                      {topic().topic}
                    </Text>
                    <Text
                      variant="micro"
                      tone={DEPTH[topic().depth]}
                      class="ml-auto shrink-0"
                    >
                      {topic().depth} · {plural(topic().source_count, "source")}
                    </Text>
                  </span>
                  <For each={topic().gaps} keyed={false}>
                    {(gap) => (
                      <Text variant="micro" tone="dim">
                        Missing: {gap()}
                      </Text>
                    )}
                  </For>
                </li>
              )}
            </For>
          </ul>
        </SurfaceSection>
      </Show>
      <Show when={props.of.unresolved.length > 0}>
        <SurfaceSection label="Unresolved" count={props.of.unresolved.length}>
          <For each={props.of.unresolved} keyed={false}>
            {(question) => <Text variant="body">{question()}</Text>}
          </For>
        </SurfaceSection>
      </Show>
    </>
  );
}

/** Links only for web addresses: a source is the agent's own text, read off pages. */
function Sources(props: { of: ReportSource[] }): JSX.Element {
  return (
    <For each={props.of} keyed={false}>
      {(source) => (
        <Show
          when={/^https?:\/\//.test(source().url ?? "") && source().url}
          fallback={
            <Text variant="micro" tone="dim" class="break-all">
              {source().ref ?? source().title ?? source().url}
            </Text>
          }
        >
          {(url) => (
            <a
              href={url()}
              target="_blank"
              rel="noopener noreferrer"
              class="break-all underline"
            >
              <Text variant="caption" tone="dim" class="hover:text-bright">
                {source().title ?? url()}
              </Text>
            </a>
          )}
        </Show>
      )}
    </For>
  );
}

/** What waits on the agent's branch. Read-only: the agent that launched it merges or
 *  discards it, so the two of them can't act on one branch at once. */
export function SubagentChanges(props: {
  agent: Subagent;
  parent: string;
  fontStep: number;
  softWrap: boolean;
}): JSX.Element {
  const openFiles = createOpenFiles();
  const [retries, setRetries] = createSignal(0);
  const conversationId = createMemo(() => props.agent.conversationId);
  const open = createMemo(() => props.agent.branchState === "open");
  const status = createMemo(() => props.agent.status);
  // Read again when one of these changes, and not on every roster read: a diff is work.
  const changes = createMemo(() => {
    status();
    retries();
    return open() ? fetchAgentChanges(conversationId()) : null;
  });
  const outcome = () =>
    props.agent.branchState === "merged"
      ? `${props.parent} merged this branch.`
      : props.agent.branchState === "discarded"
        ? `${props.parent} discarded this branch.`
        : `${props.parent} decides whether to merge it.`;
  return (
    <div class="flex h-full min-h-0 flex-col">
      <div class="flex shrink-0 flex-col gap-0.5 px-3 py-2">
        <Text variant="code" tone="bright" class="truncate">
          {props.agent.branch}
        </Text>
        <Text variant="micro" tone="dim">
          {outcome()}
        </Text>
      </div>
      <Resource
        data={changes}
        loadingLabel="Reading the branch"
        errorMessage="Couldn't read the branch"
        onRetry={() => setRetries((n) => n + 1)}
      >
        {(read) => (
          <Show when={read()}>
            {(diff) => (
              <Show
                when={diff().files.length > 0}
                fallback={
                  <EmptyState
                    icon="diff"
                    message="Nothing changed yet"
                    hint="Files this sub-agent changes on its branch appear here."
                  />
                }
              >
                <div class="min-h-0 flex-1">
                  <SurfaceBody flush>
                    <div>
                      <ChangedFiles
                        files={diff().files}
                        patch={diff().patch}
                        open={openFiles}
                        fontStep={props.fontStep}
                        softWrap={props.softWrap}
                      />
                    </div>
                  </SurfaceBody>
                </div>
              </Show>
            )}
          </Show>
        )}
      </Resource>
    </div>
  );
}
