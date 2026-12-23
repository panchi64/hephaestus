import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Disclosure,
  Markdown,
  Panel,
  Resource,
  StatusFlag,
  Text,
  Toggle,
  toast,
} from "~/ui";
import { failureText } from "~/features/library/model";
import {
  refreshBuiltInSkills,
  setBuiltInSkillEnabled,
  useBuiltInSkills,
} from "../data";
import { SHADOWED_HINT, type BuiltInSkill } from "../model";

async function handleToggle(skill: BuiltInSkill): Promise<void> {
  const next = !skill.enabled;
  try {
    await setBuiltInSkillEnabled(skill.name, next);
  } catch (err) {
    toast.error(
      failureText(
        `Couldn't ${next ? "enable" : "disable"} "${skill.name}"`,
        err,
      ),
    );
  }
}

/** The skills shipped with the app. Read-only: a row can be switched on or off
 *  and opened to read, never edited or deleted. */
export function BuiltInSkillsSection(): JSX.Element {
  const skills = useBuiltInSkills();

  return (
    <Resource
      data={skills}
      loading={<></>}
      errorMessage="Couldn't load the built-in skills"
      onRetry={refreshBuiltInSkills}
    >
      {(rows) => <BuiltInPanel skills={rows()} />}
    </Resource>
  );
}

function BuiltInPanel(props: { skills: BuiltInSkill[] }): JSX.Element {
  const skills = () => props.skills;

  return (
    <Show when={skills().length > 0}>
      <Panel
        label="Built in"
        meta={
          <Text variant="meta" tone="dim">
            {skills().length}
          </Text>
        }
        flush
      >
        <For each={skills()} keyed={(skill) => skill.name}>
          {(skill) => (
            <div class="border-b border-line px-3 py-2 last:border-b-0">
              <Disclosure
                label={skill().name}
                labelNode={
                  <span class="flex min-w-0 flex-1 flex-col items-start overflow-hidden">
                    <Text
                      variant="label"
                      tone="bright"
                      class="block w-full truncate"
                    >
                      {skill().name}
                    </Text>
                    <Text
                      variant="caption"
                      tone="dim"
                      class="block w-full truncate"
                    >
                      {skill().description}
                    </Text>
                    <Show when={skill().shadowed}>
                      <Text
                        variant="micro"
                        tone="dim"
                        class="block w-full truncate"
                      >
                        {SHADOWED_HINT}
                      </Text>
                    </Show>
                  </span>
                }
                trailing={
                  <Show when={skill().shadowed}>
                    <StatusFlag>Shadowed</StatusFlag>
                  </Show>
                }
                actions={
                  <Toggle
                    checked={skill().enabled}
                    onChange={() => void handleToggle(skill())}
                  />
                }
                rowClass="gap-3"
                class="mt-2"
              >
                <div class="scrollbar-thin max-h-[28rem] overflow-auto">
                  <Markdown dense>{skill().body}</Markdown>
                </div>
              </Disclosure>
            </div>
          )}
        </For>
      </Panel>
    </Show>
  );
}
