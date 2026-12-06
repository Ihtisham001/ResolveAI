/**
 * Reply assistant calls and helpers (P7-T5). A suggestion is only a draft: sending stays the
 * composer's explicit action, and the agent's decision (used with the sent reply, or discarded)
 * is recorded for audit (FR-6.6).
 */

import type { ApiFetch } from "@/lib/api/client";
import type { ReplySuggestion } from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

export const assistantApi = {
  suggest(api: ApiFetch, ticketId: string): Promise<ReplySuggestion> {
    if (!isUuid(ticketId)) throw new TypeError("not a ticket id");
    return api<ReplySuggestion>(`/tickets/${ticketId}/reply-suggestions`, { method: "POST" });
  },
  decide(
    api: ApiFetch,
    suggestionId: string,
    decision: { status: "used"; message_id: string } | { status: "discarded" },
  ): Promise<ReplySuggestion> {
    if (!isUuid(suggestionId)) throw new TypeError("not a suggestion id");
    return api<ReplySuggestion>(`/reply-suggestions/${suggestionId}/decision`, {
      method: "POST",
      body: decision,
    });
  },
};

const CITATION = /\s*\[\d+(?:\s*,\s*\d+)*\]/g;

/** The draft as the customer should read it: the [n] source markers are for the agent only. */
export function draftForReply(draft: string): string {
  return draft
    .replace(CITATION, "")
    .replace(/[ \t]+([.,!?;:])/g, "$1")
    .trim();
}

/** Put a draft into the composer: the draft alone, or after what the agent already wrote. */
export function insertDraft(current: string, draft: string): string {
  const text = draftForReply(draft);
  return current.trim() ? `${current.trimEnd()}\n\n${text}` : text;
}

/** Split a draft into text and [n] markers, so citations can be shown as source links. */
export function draftParts(draft: string): { text: string; sources?: number[] }[] {
  const parts: { text: string; sources?: number[] }[] = [];
  let last = 0;
  for (const match of draft.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
    if (match.index > last) parts.push({ text: draft.slice(last, match.index) });
    parts.push({ text: match[0], sources: match[1].split(",").map((n) => Number(n.trim())) });
    last = match.index + match[0].length;
  }
  if (last < draft.length) parts.push({ text: draft.slice(last) });
  return parts;
}
