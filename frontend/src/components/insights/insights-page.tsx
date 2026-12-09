"use client";

/**
 * Insights (P10-T3; FR-9.4, FR-9.6): what the nightly detectors found, newest window first.
 * Each insight says what changed, against which baseline, and links to the tickets behind it;
 * its evidence (the test, its statistics and the daily series) opens on demand. Admins can
 * acknowledge, dismiss or reopen an insight, and run the detectors now (once per 10 minutes).
 */

import { ChevronDown, ChevronUp, ExternalLink, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import {
  useInsight,
  useInsights,
  useRunInsights,
  useSetInsightStatus,
} from "@/components/insights/hooks";
import { EmptyState, ErrorState, FormError } from "@/components/portal/shared";
import { RowsSkeleton } from "@/components/settings/team-page";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Insight, InsightStatus } from "@/lib/api/types";
import {
  changeLabel,
  comparison,
  dailySeries,
  dayRange,
  metricValue,
  runNotice,
  STATUS_LABELS,
  STATUS_TABS,
  ticketsHref,
  TYPE_LABELS,
} from "@/lib/insights/format";

export function InsightsPage() {
  const [status, setStatus] = useState<InsightStatus | null>("new");
  const [notice, setNotice] = useState("");
  const insights = useInsights(status);
  const tab = STATUS_TABS.find((t) => t.value === status) ?? STATUS_TABS[0];

  return (
    <section aria-labelledby="insights-heading" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="insights-heading" className="text-xl font-semibold">
            Insights
          </h1>
          <p className="max-w-prose text-sm text-muted-foreground">
            Unusual changes in ticket volume, sentiment and resolution time, found each night by
            comparing the last 7 days with the weeks before.
          </p>
        </div>
        <RunButton onDone={setNotice} />
      </div>
      <p role="status" className="sr-only">
        {notice}
      </p>
      <div role="group" aria-label="Show insights" className="flex flex-wrap gap-2">
        {STATUS_TABS.map((t) => (
          <Button
            key={t.label}
            size="sm"
            variant={t.value === status ? "default" : "outline"}
            aria-pressed={t.value === status}
            onClick={() => setStatus(t.value)}
          >
            {t.label}
          </Button>
        ))}
      </div>
      {insights.isPending ? (
        <RowsSkeleton label="Loading insights" />
      ) : insights.isError ? (
        <ErrorState
          error={insights.error}
          title="Could not load the insights"
          onRetry={() => void insights.refetch()}
        />
      ) : insights.data.length === 0 ? (
        <EmptyState
          title={status === null ? "No insights yet" : `No ${tab.label.toLowerCase()} insights`}
        >
          {status === "new" || status === null
            ? "Nothing unusual has been found. Insights need a few weeks of tickets to compare against."
            : null}
        </EmptyState>
      ) : (
        <ul className="flex flex-col gap-3" aria-label="Insights">
          {insights.data.map((insight) => (
            <li key={insight.id}>
              <InsightCard insight={insight} onChanged={setNotice} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function RunButton({ onDone }: { onDone: (notice: string) => void }) {
  const run = useRunInsights();
  return (
    <div className="flex flex-col items-end gap-2">
      <Button
        variant="outline"
        size="sm"
        disabled={run.isPending}
        onClick={() =>
          run.mutate(undefined, {
            onSuccess: (result) => onDone(runNotice(result.last_day, result.insights_stored)),
          })
        }
      >
        <RefreshCw aria-hidden className={run.isPending ? "animate-spin" : undefined} />
        {run.isPending ? "Checking…" : "Check now"}
      </Button>
      {run.isError && <FormError error={run.error} fallback="The check could not be run." />}
    </div>
  );
}

const NEXT_STATUSES: Record<InsightStatus, { status: InsightStatus; label: string }[]> = {
  new: [
    { status: "acknowledged", label: "Acknowledge" },
    { status: "dismissed", label: "Dismiss" },
  ],
  acknowledged: [
    { status: "dismissed", label: "Dismiss" },
    { status: "new", label: "Reopen" },
  ],
  dismissed: [{ status: "new", label: "Reopen" }],
};

function InsightCard({
  insight,
  onChanged,
}: {
  insight: Insight;
  onChanged: (notice: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const save = useSetInsightStatus();
  const evidenceId = useId();
  const title = TYPE_LABELS[insight.insight_type];
  const scope = insight.scope.category_id
    ? (insight.scope.category_name ?? "A deleted category")
    : "All tickets";
  const change = changeLabel(insight.change_pct);

  return (
    <article
      aria-label={`${title}: ${scope}`}
      data-testid="insight"
      className="flex flex-col gap-3 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-medium">
            {title} <span className="text-muted-foreground">· {scope}</span>
          </h2>
          <p className="text-xs text-muted-foreground">
            {dayRange(insight.current_period)}, against {dayRange(insight.baseline_period)}
          </p>
        </div>
        <Badge variant={insight.status === "new" ? "default" : "secondary"}>
          {STATUS_LABELS[insight.status]}
        </Badge>
      </div>
      <p className="text-sm">{insight.narrative}</p>
      <p className="text-sm tabular-nums">
        {comparison(insight)}
        {change && <span className="ml-2 font-semibold">{change}</span>}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        {NEXT_STATUSES[insight.status].map((next) => (
          <Button
            key={next.status}
            size="sm"
            variant="outline"
            disabled={save.isPending}
            onClick={() =>
              save.mutate(
                { id: insight.id, status: next.status },
                {
                  onSuccess: (saved) =>
                    onChanged(`${title} (${scope}) marked ${STATUS_LABELS[saved.status]}.`),
                },
              )
            }
          >
            {next.label}
          </Button>
        ))}
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={open}
          aria-controls={evidenceId}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? <ChevronUp aria-hidden /> : <ChevronDown aria-hidden />}
          Evidence
        </Button>
      </div>
      {save.isError && <FormError error={save.error} fallback="The change could not be saved." />}
      <div id={evidenceId} hidden={!open}>
        {open && <Evidence insight={insight} />}
      </div>
    </article>
  );
}

const STATISTICS: { key: string; label: string; format?: (value: number) => string }[] = [
  { key: "z", label: "z-score", format: (v) => v.toFixed(2) },
  { key: "p_value", label: "p-value", format: (v) => (v < 0.001 ? "< 0.001" : v.toFixed(3)) },
  { key: "u", label: "U statistic", format: (v) => v.toFixed(1) },
  { key: "current_negative", label: "Negative (last 7 days)" },
  { key: "current_analysed", label: "Analysed (last 7 days)" },
  { key: "baseline_negative", label: "Negative (baseline)" },
  { key: "baseline_analysed", label: "Analysed (baseline)" },
];

function Evidence({ insight }: { insight: Insight }) {
  const detail = useInsight(insight.id, true);
  if (detail.isPending) return <RowsSkeleton label="Loading evidence" />;
  if (detail.isError)
    return (
      <ErrorState
        error={detail.error}
        title="Could not load the evidence"
        onRetry={() => void detail.refetch()}
      />
    );
  const evidence = detail.data.evidence;
  const href = ticketsHref(evidence);
  const series = dailySeries(evidence);
  const current = insight.current_period;
  const stats = STATISTICS.filter(({ key }) => typeof evidence[key] === "number");

  return (
    <div className="flex flex-col gap-3 border-t pt-3 text-sm">
      {typeof evidence.test === "string" && (
        <p>
          <span className="text-muted-foreground">Test: </span>
          {evidence.test}
        </p>
      )}
      {stats.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-3">
          {stats.map(({ key, label, format }) => {
            const value = evidence[key] as number;
            return (
              <div key={key}>
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="tabular-nums">{format ? format(value) : value}</dd>
              </div>
            );
          })}
        </dl>
      )}
      {href && (
        <Link
          href={href}
          className={buttonVariants({ variant: "outline", size: "sm", className: "self-start" })}
        >
          <ExternalLink aria-hidden /> View the tickets ({dayRange(current)})
        </Link>
      )}
      {series.length > 0 && (
        <div className="max-h-72 overflow-y-auto rounded-lg border">
          <Table aria-label="Daily values">
            <TableHeader>
              <TableRow>
                <TableHead>Day</TableHead>
                <TableHead className="text-right">Value</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {series.map(([day, value]) => {
                const inCurrent = day >= current.start && day <= current.end;
                return (
                  <TableRow key={day} data-current={inCurrent || undefined}>
                    <TableCell className={inCurrent ? "font-medium" : undefined}>
                      {day}
                      {inCurrent && <span className="sr-only"> (last 7 days)</span>}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {value === null ? "—" : metricValue(insight.metric, value)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
