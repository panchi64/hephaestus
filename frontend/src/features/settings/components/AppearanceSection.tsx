import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ACCENT_TOKENS,
  Button,
  ColorField,
  Divider,
  Panel,
  Row,
  Segmented,
  Stack,
  Text,
  accentOverrides,
  accentValue,
  hasAccentOverrides,
  isAccentOverridden,
  resetAccent,
  resetAllAccents,
  restoreAccents,
  setAccent,
  toast,
  useTheme,
  type SegmentedOption,
  type ThemeMode,
  type ThemePreference,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { SettingRow } from "./SettingRow";

const THEMES: SegmentedOption<ThemePreference>[] = [
  { value: "phosphor", label: "Phosphor" },
  { value: "paper", label: "Paper" },
  { value: "system", label: "System" },
];

const MODE_LABEL: Record<ThemeMode, string> = {
  phosphor: "Phosphor",
  paper: "Paper",
};

export function AppearanceSection(): JSX.Element {
  const theme = useTheme();
  // Accents are per mode, and only the one on screen is editable.
  const mode = () => theme.resolved;

  const resetAll = () => {
    const previous = resetAllAccents();
    toast.success("Accent colors reset", {
      action: {
        label: "Undo",
        onClick: () => restoreAccents(previous),
        outlivesLock: true,
      },
    });
  };

  return (
    <Stack gap={4}>
      <SettingsPageHeader section="appearance" />
      <Panel>
        <SettingRow
          label="Theme"
          description="Phosphor is dark, Paper is light. Stored locally on this device."
          class="flex-wrap"
        >
          <Segmented
            aria-label="Theme"
            fill={false}
            options={THEMES}
            value={theme.preference}
            onChange={theme.set}
          />
        </SettingRow>
      </Panel>

      <Panel label="Accent colors">
        <Stack gap={3}>
          <Row gap={4} align="center" justify="between">
            <Stack gap={1} class="min-w-0">
              <Text variant="caption" tone="dim">
                Editing the {MODE_LABEL[mode()]} palette. Each mode keeps its
                own colors; switch the theme above to edit the other. Stored
                locally on this device.
              </Text>
            </Stack>
            {/* `accentOverrides()` is the reactive read; `hasAccentOverrides` alone
                wouldn't re-run. */}
            <Show when={accentOverrides() && hasAccentOverrides()}>
              <Button
                variant="ghost"
                size="sm"
                class="shrink-0"
                onClick={resetAll}
              >
                Reset all
              </Button>
            </Show>
          </Row>

          <Divider />

          <Stack gap={3}>
            <For each={ACCENT_TOKENS}>
              {(spec) => (
                <ColorField
                  label={spec.label}
                  description={spec.description}
                  mode={mode()}
                  value={accentValue(mode(), spec.token)}
                  // Dragging the OS picker fires `input` continuously: repaint
                  // every frame, write to storage only when it settles.
                  onInput={(hex) =>
                    setAccent(mode(), spec.token, hex, { persist: false })
                  }
                  onChange={(hex) => setAccent(mode(), spec.token, hex)}
                  onReset={
                    isAccentOverridden(mode(), spec.token)
                      ? () => resetAccent(mode(), spec.token)
                      : undefined
                  }
                />
              )}
            </For>
          </Stack>
        </Stack>
      </Panel>
    </Stack>
  );
}
