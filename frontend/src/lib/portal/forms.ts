/**
 * Portal form rules (P3-T6), mirroring the API's limits (OpenAPI schemas). Field names match the
 * API's, so server field errors map onto the same fields. The server stays authoritative.
 */

import { z } from "zod";

export const MAX_BODY = 10_000;

const trimmed = (min: number, max: number, tooShort: string) =>
  z
    .string()
    .trim()
    .min(min, tooShort)
    .max(max, `At most ${max.toLocaleString("en")} characters.`);

export const newTicketSchema = z.object({
  subject: trimmed(5, 200, "Enter a subject of at least 5 characters."),
  description: trimmed(20, MAX_BODY, "Describe the problem in at least 20 characters."),
  category_id: z.string(),
});

export const replySchema = z.object({ body: trimmed(1, MAX_BODY, "Write a message.") });

export const reopenSchema = z.object({
  message: trimmed(1, MAX_BODY, "Tell us what is still wrong."),
});

export const feedbackSchema = z.object({
  rating: z.number().int().min(1, "Choose a rating.").max(5),
  comment: z.string().trim().max(2000, "At most 2,000 characters."),
});

/** First message per field, or null when valid. */
export function fieldErrors<T>(
  schema: z.ZodType<T>,
  values: unknown,
): Record<string, string> | null {
  const result = schema.safeParse(values);
  if (result.success) return null;
  const errors: Record<string, string> = {};
  for (const issue of result.error.issues) {
    const key = String(issue.path[0] ?? "form");
    errors[key] ??= issue.message;
  }
  return errors;
}
