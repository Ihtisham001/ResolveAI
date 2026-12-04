import { Badge } from "@/components/ui/badge";
import type { TicketPriority, TicketStatus } from "@/lib/api/types";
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
