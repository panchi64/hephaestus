import { Match, Show, Switch } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  ErrorState,
  ListGroupHeader,
  LoadingText,
  Row,
  Text,
  Tooltip,
  type ErrorStateProps,
} from "~/ui";
import type { ChatSummary } from "../model";
import { PRIVATE_SECTION } from "../railArrivals";
import { SessionRows, type SessionRowsProps } from "./SessionRows";

export interface PrivateSectionProps extends SessionRowsProps {
  /** Every thread in the area, nested ones included. */
  sessions: ChatSummary[];
  unlocked: boolean;
  /** The list hasn't been read since the area opened, so no rows doesn't mean none. */
  loading: boolean;
  /** Why that read failed. */
  failure?: Pick<ErrorStateProps, "message" | "hint" | "onRetry">;
  /** A search is on, so no rows means no matches. */
  filtered: boolean;
  onUnlock: () => void;
  onLock: () => void;
  /** Stage a new thread filed in the area. */
  onNewThread: () => void;
}

/** The Private area at the foot of the rail. Locked, it is a heading and an Unlock
 *  control, with no titles and no count: the backend withholds the rows, and a count
 *  would still say how much is in there. */
export function PrivateSection(props: PrivateSectionProps): JSX.Element {
  return (
    <div class="pb-1" data-section={PRIVATE_SECTION}>
      <ListGroupHeader
        variant="plate"
        label="Private"
        count={
          props.unlocked && !props.loading ? props.sessions.length : undefined
        }
        aside={
          <Show
            when={props.unlocked}
            fallback={
              <Button
                variant="ghost"
                size="sm"
                leading="lock"
                onClick={() => props.onUnlock()}
              >
                Unlock
              </Button>
            }
          >
            <Row gap={1}>
              {/* Delayed: these land under the pointer that pressed Unlock. */}
              <Tooltip label="New private thread" side="right" delay={600}>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="plus"
                  aria-label="New private thread"
                  class="size-7 shrink-0"
                  onClick={() => props.onNewThread()}
                />
              </Tooltip>
              <Tooltip label="Lock private threads" side="right" delay={600}>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="lock"
                  aria-label="Lock private threads"
                  class="size-7 shrink-0"
                  onClick={() => props.onLock()}
                />
              </Tooltip>
            </Row>
          </Show>
        }
      />
      <Show when={props.unlocked}>
        <Switch
          fallback={
            <SessionRows
              nesting={props.nesting}
              currentId={props.currentId}
              menu={props.menu}
              onSelect={props.onSelect}
              unread={props.unread}
            />
          }
        >
          <Match when={props.loading && props.failure}>
            {(failure) => (
              <ErrorState
                message={failure().message}
                hint={failure().hint}
                onRetry={failure().onRetry}
              />
            )}
          </Match>
          <Match when={props.loading}>
            <div class="px-3 py-1.5">
              <LoadingText />
            </div>
          </Match>
          <Match when={props.sessions.length === 0}>
            <Text variant="caption" tone="dim" class="block px-3 py-1.5">
              {props.filtered
                ? "No matches"
                : "No private threads. Start one with +, or move a thread here from its menu."}
            </Text>
          </Match>
        </Switch>
      </Show>
    </div>
  );
}
