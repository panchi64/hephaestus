import { createMemo, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { DiffView, Text, type TextTone } from "~/ui";
import type { FileChange } from "../data";
import { changeWord, isLargeDiff, riskGroups } from "../fileChanges";
import { ChangeFileRow, type OpenFiles } from "./ChangeFileRow";

const RISK: Record<string, { label: string; tone: TextTone }> = {
  high: { label: "High risk", tone: "alert" },
  elevated: { label: "Elevated risk", tone: "warn" },
  normal: { label: "The rest", tone: "dim" },
};

/** A branch's files in the backend's order, with a heading wherever the risk changes. */
export function ChangedFiles(props: {
  files: FileChange[];
  patch: string;
  open: OpenFiles;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const groups = createMemo(() => riskGroups(props.files));
  const ranked = (): boolean => groups().some(({ risk }) => risk !== "normal");
  return (
    <For each={groups()} keyed={(group) => group.risk}>
      {(group) => {
        const risk = () =>
          RISK[group().risk] ?? { label: `${group().risk} risk`, tone: "dim" };
        return (
          <div>
            <Show when={ranked()}>
              <div class="flex items-baseline gap-2 border-b border-line px-3 pt-3 pb-1">
                <Text as="h4" variant="plate" tone={risk().tone}>
                  {risk().label}
                </Text>
                <Text variant="micro" tone="dim" class="tabular-nums">
                  {group().files.length}
                </Text>
              </div>
            </Show>
            <For each={group().files} keyed={(file) => file.path}>
              {(file) => (
                <BranchFile
                  file={file()}
                  patch={props.patch}
                  open={props.open.has(file().path)}
                  onToggle={() => props.open.toggle(file().path)}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              )}
            </For>
          </div>
        );
      }}
    </For>
  );
}

function BranchFile(props: {
  file: FileChange;
  patch: string;
  open: boolean;
  onToggle: () => void;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const file = () => props.file;
  /** The backend's reason, where the file is ranked. An ordinary file's says nothing its
   *  name doesn't. */
  const details = (): string[] => [
    ...(file().oldPath ? [`Was ${file().oldPath}`] : []),
    ...(file().risk === "normal" ? [] : [file().reason]),
    ...(file().binary ? ["Not a text file"] : []),
    ...(isLargeDiff(file()) ? ["Large diff"] : []),
  ];
  return (
    <ChangeFileRow
      path={file().path}
      status={changeWord(file().status)}
      gone={file().status === "deleted"}
      size={
        file().binary
          ? undefined
          : { added: file().insertions, removed: file().deletions }
      }
      detail={
        details().length > 0 ? (
          <Text variant="caption" tone="dim" class="min-w-0 break-words">
            {details().join(" · ")}
          </Text>
        ) : undefined
      }
      open={props.open}
      onToggle={props.onToggle}
    >
      <DiffView
        flow
        diff={props.patch}
        file={file().path}
        fontStep={props.fontStep}
        softWrap={props.softWrap}
      />
    </ChangeFileRow>
  );
}
