import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Row, Text, Tooltip } from "~/ui";
import type { ProjectRepo } from "../model";

/** A project's git state in one line. A worktree branches from the base ref, so Talos
 *  can't see uncommitted work there; the count makes that readable up front. */
export function RepoStatus(props: { repo: ProjectRepo }): JSX.Element {
  return (
    <Row gap={3} class="items-center">
      <Show
        when={props.repo.exists}
        fallback={
          <Text variant="micro" tone="alert">
            Path missing
          </Text>
        }
      >
        <Show
          when={props.repo.isGitRepo}
          fallback={
            <Tooltip label="A worktree needs a repository. Talos offers to create one.">
              <Text variant="micro" tone="dim">
                Not a repo
              </Text>
            </Tooltip>
          }
        >
          <Show when={props.repo.currentBranch}>
            {(branch) => (
              <Text variant="micro" tone="dim">
                {branch()}
              </Text>
            )}
          </Show>
          <Show
            when={(props.repo.uncommittedChanges ?? 0) > 0}
            fallback={
              <Text variant="micro" tone="nominal">
                Clean
              </Text>
            }
          >
            <Tooltip label="Talos doesn't see uncommitted changes: its worktree branches from the base ref.">
              <Text variant="micro" tone="warn">
                {props.repo.uncommittedChanges} uncommitted
              </Text>
            </Tooltip>
          </Show>
        </Show>
      </Show>
    </Row>
  );
}
