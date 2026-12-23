import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import { StatusFlag, Text, toast } from "~/ui";
import {
  compareByName,
  compareByUpdated,
  LibraryDirectory,
} from "~/features/library";
import { failureText } from "~/features/library/model";
import { bytes, relativeTime } from "~/lib/format";
import {
  deleteSkillWithConfirm,
  exportSkillWithToast,
  setSkillPinnedWithToast,
  setSkillPublishedWithToast,
} from "../actions";
import { importSkill, refreshSkills, useSkills } from "../data";
import {
  PIN_DRAFT_HINT,
  skillSourceFlag,
  skillStatusFlag,
  skillStatusLabel,
} from "../model";
import { BuiltInSkillsSection } from "../components/BuiltInSkillsSection";
import { NewSkillDialog } from "../components/NewSkillDialog";
import { SkillDraftsSection } from "../components/SkillDraftsSection";

export function SkillsDirectoryScreen(props: {
  /** Open a skill's read view. The directory lives inside the settings dialog,
   *  which owns that second level, so where "open" goes is the caller's
   *  business rather than a route this component hard-codes. */
  onOpen: (id: string) => void;
  /** Open a skill straight into editing. */
  onEdit: (id: string) => void;
}): JSX.Element {
  const skills = useSkills();
  const skillsRead = createSettled(skills);
  const [newOpen, setNewOpen] = createSignal(false);
  const [importing, setImporting] = createSignal(false);

  async function handleImport(file: File | undefined): Promise<void> {
    if (!file || importing()) return;
    setImporting(true);
    try {
      const { skill, warnings } = await importSkill(file);
      toast.success(`Imported "${skill.name}" as a draft`, {
        action: {
          label: "Open",
          onClick: () => props.onOpen(skill.id),
          outlivesLock: true,
        },
      });
      // Everything the backend flagged about the bundle, verbatim — the operator
      // reads these before deciding to publish.
      for (const warning of warnings) toast.warn(warning);
    } catch (err) {
      toast.error(failureText("Couldn't import the bundle", err));
    } finally {
      setImporting(false);
    }
  }

  const totalBytes = () =>
    (skillsRead.value() ?? []).reduce((sum, s) => sum + s.sizeBytes, 0);

  return (
    <LibraryDirectory
      section="skills"
      noun="skill"
      nouns="skills"
      icon="note"
      items={skills()}
      onRetry={refreshSkills}
      sorts={{
        recent: { label: "Newest", compare: compareByUpdated },
        name: { label: "Name", compare: compareByName },
      }}
      initialSort="recent"
      initialDir="desc"
      bandExtra={[{ label: "Bundles", value: bytes(totalBytes()) }]}
      importHint="Accepts an Agent Skills bundle (.zip) or a lone SKILL.md. The bundle keeps its supporting files, and anything unusual about it is reported as a warning."
      draftHint="Talos never sees a draft. Publishing is what makes a skill's instructions something Talos will follow. Imported bundles always land as drafts so you can read them first."
      importAccept=".zip,.md"
      importing={importing()}
      onImport={(file) => void handleImport(file)}
      onNew={() => setNewOpen(true)}
      onOpen={(skill) => props.onOpen(skill.id)}
      emptyCreateHint="Create a skill or import an Agent Skills bundle."
      rowRight={(skill) => (
        <>
          {/* Shown for any bundle that has files at all — a row that drops the
              field at one file would make the column jump. */}
          <Show when={skill.fileCount > 0}>
            <Text variant="micro" tone="dim">
              {skill.fileCount} {skill.fileCount === 1 ? "File" : "Files"} ·{" "}
              {bytes(skill.sizeBytes)}
            </Text>
          </Show>
          <Show when={skill.source !== "authored"}>
            <StatusFlag status={skillSourceFlag[skill.source]}>
              {skill.source.toUpperCase()}
            </StatusFlag>
          </Show>
          <StatusFlag status={skillStatusFlag(skill.published)}>
            {skillStatusLabel(skill.published)}
          </StatusFlag>
          <Show when={skill.pinned}>
            <StatusFlag status="idle">PINNED</StatusFlag>
          </Show>
          <Text variant="micro" tone="dim">
            {relativeTime(skill.updatedAt)}
          </Text>
        </>
      )}
      menuItems={(skill) => [
        {
          label: "Edit",
          icon: "edit",
          onSelect: () => props.onEdit(skill.id),
        },
        {
          label: "Export",
          icon: "download",
          onSelect: () => void exportSkillWithToast(skill),
        },
        {
          label: skill.published ? "Unpublish" : "Publish",
          icon: "check",
          onSelect: () =>
            void setSkillPublishedWithToast(skill, !skill.published, true),
        },
        {
          label: skill.pinned ? "Unpin" : "Pin to brief",
          icon: "check",
          disabled: !skill.published,
          hint: PIN_DRAFT_HINT,
          onSelect: () =>
            void setSkillPinnedWithToast(skill, !skill.pinned, true),
        },
        {
          label: "Delete",
          icon: "trash",
          danger: true,
          onSelect: () => void deleteSkillWithConfirm(skill),
        },
      ]}
    >
      <NewSkillDialog
        open={newOpen()}
        onClose={() => setNewOpen(false)}
        onCreated={(id) => {
          setNewOpen(false);
          props.onEdit(id);
        }}
      />
      <SkillDraftsSection />
      <BuiltInSkillsSection />
    </LibraryDirectory>
  );
}
