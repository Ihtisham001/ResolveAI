/** SLA policy form helpers (P9-T1). Limits mirror the API (1 minute to one year). */

export const MAX_MINUTES = 525_600;

/** 90 → "1 h 30 min", 2880 → "2 d", 45 → "45 min". */
export function formatMinutes(total: number): string {
  const days = Math.floor(total / 1440);
  const hours = Math.floor((total % 1440) / 60);
  const minutes = total % 60;
  const parts = [days && `${days} d`, hours && `${hours} h`, minutes && `${minutes} min`];
  return parts.filter(Boolean).join(" ") || "0 min";
}

function minutesProblem(value: string): string | null {
  if (!/^\d+$/.test(value.trim())) return "Enter a whole number of minutes.";
  const minutes = Number(value);
  if (minutes < 1) return "Must be at least 1 minute.";
  if (minutes > MAX_MINUTES) return "Must be at most one year.";
  return null;
}

/** Field problems of the policy form, by field; empty when it can be sent. */
export function slaPolicyProblems(values: {
  name: string;
  firstResponse: string;
  resolution: string;
}): Record<string, string> {
  const problems: Record<string, string> = {};
  const name = values.name.trim();
  if (!name) problems.name = "Enter a name.";
  else if (name.length > 100) problems.name = "Use at most 100 characters.";
  const first = minutesProblem(values.firstResponse);
  if (first) problems.firstResponse = first;
  const resolution = minutesProblem(values.resolution);
  if (resolution) problems.resolution = resolution;
  else if (!first && Number(values.resolution) <= Number(values.firstResponse))
    problems.resolution = "Must be longer than the first response time.";
  return problems;
}
