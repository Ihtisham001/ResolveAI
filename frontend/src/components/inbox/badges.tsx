import { Badge } from "@/components/ui/badge";
import type { TicketPriority, TicketSla, TicketStatus } from "@/lib/api/types";
import { slaHeadline } from "@/lib/inbox/sla";
import { PRIORITY_LABELS, STATUS_LABELS } from "@/lib/inbox/query";

const URGENT =
  "border-red-300 bg-red-50 text-red-900 dark:border-red-400/40 dark:bg-red-400/10 dark:text-red-200";

export function TicketStatusBadge({ status }: { status: TicketStatus }) {
  if (status === "escalated") {
    return (
      <Badge variant="outline" className={URGENT} data-status={status}>
        {STATUS_LABELS[status]}
      </Badge>
    );
  }
  const variant =
    status === "pending"
      ? "attention"
      : status === "resolved" || status === "closed"
        ? "success"
        : "secondary";
  return (
    <Badge variant={variant} data-status={status}>
      {STATUS_LABELS[status]}
    </Badge>
  );
}

export function PriorityBadge({ priority }: { priority: TicketPriority }) {
  if (priority === "critical") {
    return (
      <Badge variant="outline" className={URGENT} data-priority={priority}>
        {PRIORITY_LABELS[priority]}
      </Badge>
    );
  }
  return (
    <Badge
      variant={priority === "high" ? "attention" : "outline"}
      className={priority === "low" ? "text-muted-foreground" : undefined}
      data-priority={priority}
    >
      {PRIORITY_LABELS[priority]}
    </Badge>
  );
}

/** The ticket's most urgent SLA target (P9-T2): nothing when no policy applies or all are met.
 * With a resolved or closed `status`, only a fixed "SLA breached" for a missed target. */
export function SlaBadge({
  sla,
  status,
  now,
}: {
  sla: TicketSla | null | undefined;
  status?: TicketStatus;
  now?: number;
}) {
  const headline = slaHeadline(sla, now, status);
  if (!headline) return null;
  const className =
    headline.state === "breached"
      ? URGENT
      : headline.state === "at_risk"
        ? undefined
        : "text-muted-foreground";
  return (
    <Badge
      variant={headline.state === "at_risk" ? "attention" : "outline"}
      className={className}
      data-sla={headline.state}
      title={headline.title}
    >
      {headline.label}
    </Badge>
  );
}
