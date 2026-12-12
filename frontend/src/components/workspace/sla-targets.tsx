import type { SlaTarget, TicketSla } from "@/lib/api/types";
import { formatDateTime } from "@/lib/portal/format";

const STATE_LABELS: Record<NonNullable<SlaTarget["state"]>, string> = {
  on_track: "on track",
  at_risk: "at risk",
  breached: "breached",
  met: "met",
};

function targetLabel(target: SlaTarget): string {
  if (!target.state) return "no longer applies";
  if (target.state === "breached" && target.met_at) {
    return `met late, ${formatDateTime(target.met_at)}`;
  }
  return STATE_LABELS[target.state];
}

/** Both SLA targets of a ticket with their due times (P9-T2). */
export function SlaTargets({ sla }: { sla: TicketSla }) {
  const rows = [
    ["First response", sla.first_response],
    ["Resolution", sla.resolution],
  ] as const;
  return (
    <ul className="text-xs text-muted-foreground" aria-label="SLA targets">
      {rows.map(([name, target]) => (
        <li key={name}>
          {name}: <time dateTime={target.due_at}>{formatDateTime(target.due_at)}</time>
          {" · "}
          {targetLabel(target)}
        </li>
      ))}
    </ul>
  );
}
