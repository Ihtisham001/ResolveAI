/** Workload form helpers (P9-T3). Limits mirror the API (1 to 500 open tickets). */

export function capacityProblem(value: string): string | null {
  if (!/^\d+$/.test(value.trim())) return "Enter a whole number.";
  const n = Number(value);
  if (n < 1 || n > 500) return "Must be between 1 and 500.";
  return null;
}
