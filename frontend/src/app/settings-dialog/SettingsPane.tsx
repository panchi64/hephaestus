import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  AgentToolsPanel,
  AppearanceSection,
  ChatSection,
  ClearDataSection,
  ModelsScreen,
  KeyboardSection,
  OfflineSection,
  PlatformVmSection,
  PrivateChatsSection,
  SearchProvidersPanel,
} from "~/features/settings";
import { McpScreen } from "~/features/mcp";
import { MemoryTimelineScreen } from "~/features/memory";
import { ProjectsScreen } from "~/features/projects";
import { AgentsSection } from "~/features/agents";
import { PluginsSection } from "~/features/plugins";
import { SkillsSection } from "~/features/skills";
import { WorkflowsSection } from "~/features/workflows";
import { VaultScreen } from "~/features/vault";
import { ApiTokensScreen } from "~/features/tokens";
import { AccessTokensScreen } from "~/features/access-tokens";
import { IntegrationsScreen } from "~/features/integrations";
import { BackupScreen } from "~/features/backup";
import { HealthScreen } from "~/features/health";
import { PLUGIN_SETTINGS } from "~/plugins/registry";
import type { FixedSectionId, SettingsSection } from "./sections";
import { useSettingsRoute } from "./useSettingsRoute";

/**
 * The one place a section id becomes a component. `sections.ts` says what
 * exists and in what order; this says what each entry renders, and nothing else
 * knows both, so adding a section is one line in each file.
 *
 * Every value here is a **thunk**, not an element. Solid evaluates JSX eagerly,
 * so a map of elements would construct every section, and every resource behind
 * them, the moment this module is read.
 */
const SECTION_RENDERERS: Record<FixedSectionId, () => JSX.Element> = {
  appearance: () => <AppearanceSection />,
  chat: () => <ChatSection />,
  offline: () => <OfflineSection />,
  keyboard: () => <KeyboardSection />,
  "platform-vm": () => <PlatformVmSection />,
  models: () => <ModelsScreen />,
  "agent-tools": () => <AgentToolsPanel />,
  skills: () => <SkillsSection />,
  agents: () => <AgentsSection />,
  plugins: () => <PluginsSection />,
  workflows: () => <WorkflowsSection />,
  projects: () => <ProjectsScreen />,
  memory: () => <MemoryTimelineScreen />,
  mcp: () => <McpScreen />,
  integrations: () => <IntegrationsScreen />,
  "web-search": () => <SearchProvidersPanel />,
  vault: () => <VaultScreen />,
  "private-chats": () => <PrivateChatsSection />,
  "service-keys": () => <ApiTokensScreen />,
  "access-tokens": () => <AccessTokensScreen />,
  backup: () => <BackupScreen />,
  data: () => <ClearDataSection />,
  health: () => <HealthScreen />,
};

const isFixedSection = (
  section: SettingsSection,
): section is SettingsSection<FixedSectionId> =>
  section.id in SECTION_RENDERERS;

/**
 * The dialog's right column: the picked section, and only it.
 *
 * Keyed on the section id, so switching **remounts** the pane rather than
 * diffing one section into another. That is deliberate: these sections own
 * resources and local form state, and a section you navigate away from should
 * let go of both — the same reasoning that puts the whole dialog behind a mount
 * gate, applied one level down.
 */
export function SettingsPane(props: { section: SettingsSection }): JSX.Element {
  const route = useSettingsRoute();
  return (
    <Show keyed when={props.section}>
      {(section) => {
        if (isFixedSection(section)) return SECTION_RENDERERS[section.id]();
        const plugin = PLUGIN_SETTINGS.find((e) => e.section.id === section.id);
        return (
          <Show when={plugin} keyed>
            {(entry) => <entry.section.component openSection={route.show} />}
          </Show>
        );
      }}
    </Show>
  );
}
