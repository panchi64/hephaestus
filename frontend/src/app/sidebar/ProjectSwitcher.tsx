import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, Menu, Tooltip, errorText, toast } from "~/ui";
import {
  activeProjectId,
  isUnscoped,
  projectsListing,
  setActiveProject,
  setUnscoped,
} from "~/lib/stores/projects";
import { useSettingsRoute } from "~/app/settings-dialog";

/** Sentinels. Real project ids are hex, so neither can collide with one. */
const ALL = "__all__";
const NONE = "__none__";
const MANAGE = "__manage__";

/** The project scope, as a dim filter at the right end of the rail's list heading
 *  (`RECENTS · 24   All projects ▾`). It draws nothing until there is a project to
 *  scope by. */
export function ProjectSwitcher(): JSX.Element {
  const settings = useSettingsRoute();

  const options = createMemo(() => {
    const rows = (projectsListing()?.projects ?? []).filter((p) => !p.archived);
    return [
      { value: NONE, label: "Unfiled only" },
      { value: ALL, label: "All projects" },
      ...rows.map((p) => ({ value: p.id, label: p.name })),
      { value: MANAGE, label: "Manage projects…" },
    ];
  });

  /** The option just picked, while its activation is in the air. The store moves only once
   *  the backend has answered, and showing the old project until then reads as a click
   *  that didn't take. */
  const [picking, setPicking] = createSignal<string | null>(null);

  const value = (): string =>
    picking() ?? (isUnscoped() ? ALL : (activeProjectId() ?? NONE));

  const onChange = (next: string): void => {
    if (next === MANAGE) {
      settings.show("projects");
      return;
    }
    if (next === ALL) {
      // Client-side and instant, so it takes the trigger even from an activation still
      // in the air.
      setPicking(null);
      setUnscoped(true);
      return;
    }
    const wasAll = isUnscoped();
    setUnscoped(false);
    setPicking(next);
    void setActiveProject(next === NONE ? null : next)
      .catch((err: unknown) => {
        if (wasAll) setUnscoped(true);
        toast.error(`Couldn't switch project: ${errorText(err)}`);
      })
      .finally(() => {
        // An earlier activation settling late must not clear a later pick.
        if (picking() === next) setPicking(null);
      });
  };

  const current = () =>
    options().find((o) => o.value === value())?.label ?? "All projects";
  const label = () => (picking() ? `${current()} · switching…` : current());

  // Live throughout a switch: a second pick supersedes the first, and a switcher disabled
  // on a hung request would be dead with no way back.
  return (
    <Show when={(projectsListing()?.projects ?? []).length > 0}>
      <Tooltip label={`Project filter: ${label()}`} side="bottom" delay={600}>
        <Menu
          align="right"
          items={options().map((o) => ({
            label: o.value === value() ? `${o.label} ✓` : o.label,
            separated: o.value === MANAGE,
            onSelect: () => onChange(o.value),
          }))}
          trigger={
            <span
              aria-label={`Project filter: ${label()}`}
              class="flex min-w-0 items-center gap-1 font-mono text-meta text-dim hover:text-text"
            >
              <Icon name="filter" size={16} class="heph-rail-narrow" />
              <span class="heph-rail-wide min-w-0 truncate">{label()}</span>
              <Icon name="chevron-down" size={12} class="heph-rail-wide" />
            </span>
          }
        />
      </Tooltip>
    </Show>
  );
}
