import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag, Chip, confirm } from "~/ui";
import {
  LibraryDetail,
  LibraryDetailResource,
  type LibraryFileSource,
  type LibraryProperty,
} from "~/features/library";
import {
  RevisionHistory,
  refreshRevisions,
  revisionsBase,
} from "~/features/revisions";
import { relativeTime } from "~/lib/format";
import {
  deleteSkillWithConfirm,
  exportSkillWithToast,
  setSkillPinnedWithToast,
  setSkillPublishedWithToast,
} from "../actions";
import {
  deleteSkillFile,
  getSkillDocument,
  getSkillFileText,
  putSkillDocument,
  putSkillFile,
  refreshSkillDetail,
  useSkillDetail,
} from "../data";
import {
  PIN_DRAFT_HINT,
  PIN_HINT,
  skillSourceFlag,
  skillStatusFlag,
  skillStatusLabel,
  type Skill,
} from "../model";

const MAIN_FILE = "SKILL.md";

function baseName(path: string): string {
  return path.split("/").pop() ?? path;
}

function filesOf(skill: Skill): LibraryFileSource[] {
  return [
    { path: MAIN_FILE, load: () => getSkillDocument(skill.id) },
    ...skill.files.map((f) => ({
      path: f.relpath,
      load: () => getSkillFileText(skill.id, f.relpath),
    })),
  ];
}

function propertiesOf(skill: Skill): LibraryProperty[] {
  const rows: LibraryProperty[] = [
    { label: "Source", value: skill.source.toUpperCase() },
  ];
  if (skill.license) rows.push({ label: "License", value: skill.license });
  if (skill.compatibility) {
    rows.push({ label: "Compatibility", value: skill.compatibility });
  }
  if (skill.allowedTools?.length) {
    rows.push({
      label: "Allowed tools",
      value: (
        <span class="flex flex-wrap gap-1">
          <For each={skill.allowedTools}>{(tool) => <Chip>{tool}</Chip>}</For>
        </span>
      ),
    });
  }
  for (const [key, value] of Object.entries(skill.extras ?? {})) {
    rows.push({
      label: key,
      value: typeof value === "string" ? value : JSON.stringify(value),
    });
  }
  return rows;
}

/** A skill's read view, with in-place editing of `SKILL.md` and its bundle files. */
export function SkillDetailScreen(props: {
  id: string;
  onBack: () => void;
  editing?: boolean;
}): JSX.Element {
  const skill = useSkillDetail(() => props.id);

  async function remove(s: Skill): Promise<void> {
    if (await deleteSkillWithConfirm(s)) props.onBack();
  }

  async function saveFile(s: Skill, path: string, text: string): Promise<void> {
    if (path === MAIN_FILE) {
      await putSkillDocument(s.id, text);
    } else {
      await putSkillFile(s.id, path, new File([text], baseName(path)));
    }
    refreshRevisions();
  }

  async function addFile(s: Skill, relpath: string): Promise<void> {
    await putSkillFile(s.id, relpath, new File([""], baseName(relpath)));
  }

  async function removeFile(s: Skill, path: string): Promise<boolean> {
    const ok = await confirm({
      title: `Delete ${path}?`,
      detail: "The file is permanently removed from the bundle.",
      confirmLabel: "Delete",
      tone: "alert",
    });
    if (ok) await deleteSkillFile(s.id, path);
    return ok;
  }

  return (
    <LibraryDetailResource
      data={skill}
      noun="skill"
      nouns="skills"
      icon="note"
      onBack={props.onBack}
      onRetry={refreshSkillDetail}
    >
      {(s) => (
        <LibraryDetail
          backLabel="Skills"
          onBack={props.onBack}
          icon="note"
          name={s().name}
          meta={`${s().source} · updated ${relativeTime(s().updatedAt)}`}
          flags={
            <>
              <Show when={s().source !== "authored"}>
                <StatusFlag status={skillSourceFlag[s().source]}>
                  {s().source.toUpperCase()}
                </StatusFlag>
              </Show>
              <StatusFlag status={skillStatusFlag(s().published)}>
                {skillStatusLabel(s().published)}
              </StatusFlag>
              <Show when={s().pinned}>
                <StatusFlag status="idle">PINNED</StatusFlag>
              </Show>
            </>
          }
          published={s().published}
          onTogglePublished={() =>
            void setSkillPublishedWithToast(s(), !s().published, false)
          }
          pinned={s().pinned}
          onTogglePinned={() =>
            void setSkillPinnedWithToast(s(), !s().pinned, false)
          }
          pinHint={s().published ? PIN_HINT : PIN_DRAFT_HINT}
          onExport={() => void exportSkillWithToast(s())}
          canEdit
          startEditing={props.editing}
          menuItems={[
            {
              label: s().published ? "Unpublish" : "Publish",
              icon: "check",
              onSelect: () =>
                void setSkillPublishedWithToast(s(), !s().published, true),
            },
            {
              label: s().pinned ? "Unpin" : "Pin to brief",
              icon: "check",
              disabled: !s().published,
              hint: PIN_DRAFT_HINT,
              onSelect: () =>
                void setSkillPinnedWithToast(s(), !s().pinned, true),
            },
            {
              label: "Delete",
              icon: "trash",
              danger: true,
              onSelect: () => void remove(s()),
            },
          ]}
          description={s().description}
          properties={() => propertiesOf(s())}
          files={filesOf(s())}
          saveFile={(path, text) => saveFile(s(), path, text)}
          history={(edits) => (
            <RevisionHistory
              base={revisionsBase("skills", s().id)}
              unsaved={edits.dirty()}
              onRestored={() => {
                edits.discard();
                refreshSkillDetail();
              }}
            />
          )}
          onAddFile={(relpath) => addFile(s(), relpath)}
          onDeleteFile={(path) => removeFile(s(), path)}
        />
      )}
    </LibraryDetailResource>
  );
}
