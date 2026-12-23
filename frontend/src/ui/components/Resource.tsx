import { Errored, Loading, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { isApiError } from "~/lib/api";
import { LoadingText } from "./LoadingText";
import { EmptyState } from "./EmptyState";
import { ErrorState } from "./ErrorState";

export interface ResourceProps<T> {
  /** An async read, usually a `createMemo` over a router `query`. */
  data: Accessor<T>;
  /** Loading label override (default "Loading…"). */
  loadingLabel?: string;
  /** Replace the default loading affordance entirely. */
  loading?: JSX.Element;
  /** Error headline (default "Something went wrong"); reason is auto-filled. */
  errorMessage?: string;
  /** Work to run before the read is retried, such as revalidating its query. */
  onRetry?: () => void;
  /** Emptiness test, e.g. `(rows) => rows.length === 0`. */
  isEmpty?: (value: T) => boolean;
  emptyMessage?: string;
  emptyHint?: string;
  /** Replace the default empty affordance entirely. */
  empty?: JSX.Element;
  /** Rendered with the resolved, non-empty value. */
  children: (value: Accessor<T>) => JSX.Element;
}

/** The loading, error, empty and content arms for one async read, with its own
 *  boundaries so a fetch or a failure stays inside this box instead of reaching the
 *  route's. A refetch keeps the rendered content on screen.
 *  `<Resource data={things} isEmpty={(t) => !t.length}>
 *     {(things) => <List items={things()} />}
 *   </Resource>` */
export function Resource<T>(props: ResourceProps<T>): JSX.Element {
  // Takes the value even without an `isEmpty`, so a read the children never use still waits
  // and fails here.
  const filled = (value: T): boolean => !props.isEmpty?.(value);
  return (
    <Errored
      fallback={(err, reset) => (
        <ErrorState
          message={props.errorMessage}
          hint={errorText(err())}
          onRetry={() => {
            props.onRetry?.();
            reset();
          }}
        />
      )}
    >
      <Loading
        fallback={props.loading ?? <LoadingText label={props.loadingLabel} />}
      >
        <Show
          when={filled(props.data())}
          fallback={
            props.empty ?? (
              <EmptyState message={props.emptyMessage} hint={props.emptyHint} />
            )
          }
        >
          {props.children(props.data)}
        </Show>
      </Loading>
    </Errored>
  );
}

/** What went wrong, in the backend's words when it gave any. */
export function errorText(err: unknown): string {
  if (isApiError(err)) return err.detail;
  return err instanceof Error ? err.message : String(err);
}
