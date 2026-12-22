/**
 * Pure DTO-to-seam mappers for a conversation's run, metrics and rail row.
 */

import type { ActiveRun, ChatSummary, ConversationStats } from "../model";
import type {
  ActiveRunDTO,
  ConversationSummaryDTO,
  RunMetricsDTO,
} from "./wire";

export function toActiveRun(
  dto: ActiveRunDTO | null | undefined,
): ActiveRun | null {
  return dto
    ? {
        id: dto.id,
        kind: dto.kind,
        status: dto.status,
        lastSeq: dto.last_seq,
        promptMessageId: dto.prompt_message_id ?? null,
      }
    : null;
}

/** Maps both the live `run.metrics` frame and the load's `stats`, so a reload agrees.
 *  A pure rename: the backend derives every figure, and null (unmeasured) passes through. */
export function toStats(dto: RunMetricsDTO): ConversationStats {
  return {
    turns: dto.turns,
    steps: dto.steps,
    toolCalls: dto.tool_calls,
    inputTokens: dto.input_tokens,
    outputTokens: dto.output_tokens,
    cacheHitRatio: dto.cache_hit_ratio,
    llmMs: dto.llm_ms,
    toolMs: dto.tool_ms,
    ttftAvgMs: dto.ttft_avg_ms,
    tokensPerSecond: dto.output_tokens_per_second,
    costUsd: dto.cost_usd,
    savedUsd: dto.saved_usd,
    lastRequest: dto.last_request
      ? {
          route: dto.last_request.route,
          inputTokens: dto.last_request.input_tokens,
          outputTokens: dto.last_request.output_tokens,
          cacheReadTokens: dto.last_request.cache_read_tokens,
          cacheWriteTokens: dto.last_request.cache_write_tokens,
          costUsd: dto.last_request.cost_usd,
          cacheMissReason: dto.last_request.cache_miss_reason,
          cacheMissedTokens: dto.last_request.cache_missed_tokens,
        }
      : null,
  };
}

export function deriveTitle(dto: ConversationSummaryDTO): string {
  if (dto.title) return dto.title;
  if (dto.preview) return dto.preview.slice(0, 60);
  return "Untitled conversation";
}

export function toSummary(dto: ConversationSummaryDTO): ChatSummary {
  return {
    id: dto.id,
    title: deriveTitle(dto),
    updatedAt: dto.updated_at,
    createdAt: dto.created_at,
    messageCount: dto.message_count,
    preview: dto.preview ?? undefined,
    workSummary: dto.work_summary ?? undefined,
    model: dto.model ?? undefined,
    activity: dto.activity ?? undefined,
    awaitingKind: dto.awaiting_kind ?? undefined,
    lastOutcome: dto.last_outcome ?? undefined,
    workspace: dto.workspace ?? undefined,
    projectId: dto.project_id ?? undefined,
    agentName: dto.agent_name ?? undefined,
    parentId: dto.parent_id ?? undefined,
    private: dto.private || undefined,
    agentsWorking: dto.agents_working || undefined,
    agentsWaiting: dto.agents_waiting || undefined,
  };
}
