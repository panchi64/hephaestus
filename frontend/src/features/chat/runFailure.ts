/** A failed run in plain words: what went wrong with the model's endpoint and what to do. */

import { storedFailure } from "./data/stopMarker";
import type { ChatMessage } from "./model";

/** From `run.error`. `kind` is the backend's exception class, which names the cause. */
export interface RunFailure {
  kind: string | null;
  /** Empty for a failure read back from the thread, which keeps only its class and status. */
  message: string;
  status?: number | null;
}

export interface PlainFailure {
  /** What happened, as a sentence. */
  said: string;
  /** What to do next, as a sentence. */
  next: string;
  /** Whether Settings → Models is where it is put right. */
  inModels: boolean;
}

type Cause =
  | "key"
  | "model"
  | "credit"
  | "rate"
  | "length"
  | "unreachable"
  | "slow"
  | "server"
  | "load"
  | "refused"
  | "unreadable";

const PLAIN: Record<Cause, PlainFailure> = {
  key: {
    said: "The endpoint refused your API key.",
    next: "Check the key in Settings → Models, then continue.",
    inModels: true,
  },
  model: {
    said: "The endpoint has no model by that name.",
    next: "Pick another model, or check the endpoint in Settings → Models.",
    inModels: true,
  },
  credit: {
    said: "The account behind this endpoint is out of credit.",
    next: "Add credit to it, or pick another model.",
    inModels: false,
  },
  rate: {
    said: "The endpoint is limiting how many requests it takes.",
    next: "Wait a minute and continue, or pick another model.",
    inModels: false,
  },
  length: {
    said: "This thread is too long for the model.",
    next: "Use Compact now in the thread's menu, or pick a model with a larger context window.",
    inModels: false,
  },
  unreachable: {
    said: "The endpoint couldn't be reached.",
    next: "Check that its server is running and that its address in Settings → Models is right.",
    inModels: true,
  },
  slow: {
    said: "The endpoint took too long to answer.",
    next: "Continue to try again, or pick another model.",
    inModels: false,
  },
  server: {
    said: "The endpoint had a problem of its own.",
    next: "Wait a minute and continue, or pick another model.",
    inModels: false,
  },
  load: {
    said: "The endpoint couldn't load the model.",
    next: "Load it on its server first, then continue.",
    inModels: false,
  },
  refused: {
    said: "The endpoint refused the request.",
    next: "The details give its reason. Another model may accept it.",
    inModels: false,
  },
  unreadable: {
    said: "The endpoint sent an answer that couldn't be read.",
    next: "Continue to try again, or pick another model.",
    inModels: false,
  },
};

/** The classes of `pydantic_ai.exceptions`, the transport's own, and `ModelLoadError` from
 *  `agent/model_errors.py`. */
const BY_KIND: Record<string, Cause> = {
  ModelAuthenticationError: "key",
  ModelNotFoundError: "model",
  ModelQuotaExceededError: "credit",
  ModelRateLimitError: "rate",
  ModelContextWindowExceededError: "length",
  ModelConnectionError: "unreachable",
  ConnectError: "unreachable",
  ConnectTimeout: "unreachable",
  ReadError: "unreachable",
  RemoteProtocolError: "unreachable",
  ModelTimeoutError: "slow",
  ModelRequestTimeout: "slow",
  ReadTimeout: "slow",
  ModelUnavailableError: "server",
  ModelOverloadedError: "server",
  ModelServerError: "server",
  ModelLoadError: "load",
  ModelRequestRejectedError: "refused",
  ModelSchemaTooComplexError: "refused",
  ModelFeatureUnsupportedError: "refused",
  ModelEmptyResponseError: "unreadable",
  ModelInvalidResponseError: "unreadable",
};

function byStatus(status: number): Cause {
  if (status === 401 || status === 403) return "key";
  if (status === 402) return "credit";
  if (status === 404) return "model";
  if (status === 413) return "length";
  if (status === 429) return "rate";
  return status >= 500 ? "server" : "refused";
}

/** Undefined when nothing the backend sent names a cause. */
export function plainFailure(failure: RunFailure): PlainFailure | undefined {
  const { kind, message } = failure;
  if (kind && Object.hasOwn(BY_KIND, kind)) return PLAIN[BY_KIND[kind]];
  // How the library prints an HTTP error, which is all a sub-agent's row keeps of one.
  const status = failure.status ?? /^status_code: (\d{3})\b/.exec(message)?.[1];
  return status ? PLAIN[byStatus(Number(status))] : undefined;
}

export const UNKNOWN_FAILURE: PlainFailure = {
  said: "Something went wrong and this turn stopped.",
  next: "Continue to try again.",
  inModels: false,
};

/** Failures seen by this window, by the row that shows them: the thread stores no message. */
const seen = new Map<string, RunFailure>();

export const failureOf = (messageId: string): RunFailure | undefined =>
  seen.get(messageId);

/** A marked turn's failure: as this window saw it, else as the thread stored it. Undefined
 *  for another kind of stop, and for a row stored before the class was. */
export function turnFailure(
  messageId: string,
  detail: string | undefined,
): RunFailure | undefined {
  const stored = storedFailure(detail);
  if (!stored) return undefined;
  const live = failureOf(messageId);
  if (live) return live;
  return stored.kind === null
    ? undefined
    : { kind: stored.kind, status: stored.status, message: "" };
}

export function rememberFailure(messageId: string, failure: RunFailure): void {
  seen.set(messageId, failure);
}

/** Keep a failure with its turn when the thread is re-read, which gives the turn the
 *  backend's id and can move the marker to the prompt. */
export function carryFailure(
  live: readonly ChatMessage[],
  next: readonly ChatMessage[],
): void {
  const failure = live
    .map((m) => failureOf(m.id))
    .findLast((each) => each !== undefined);
  const marked = next.findLast((m) => m.blocked);
  if (failure && marked && storedFailure(marked.blockedDetail))
    rememberFailure(marked.id, failure);
}
