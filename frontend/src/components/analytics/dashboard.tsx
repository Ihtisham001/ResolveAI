"use client";

/**
 * Analytics dashboard (P8-T3; FR-7.1 to FR-7.5; UI_UX_SPECIFICATION.md "Analytics").
 *
 * One row of filters above everything (period presets, dates, category, priority, agent), then
 * KPI tiles with the previous equal-length period, the tickets-over-time column chart, the
 * breakdown bars and the agent table. Every chart is one series in the single chart hue
 * (`--chart-series`, contrast-checked in both themes), so none needs a legend; each has a hover
 * or focus tooltip and a table view with the same numbers. CSV exports come from the API.
 */

import { ArrowDown, ArrowUp, Download, Minus } from "lucide-react";
import { useId, useMemo, useState } from "react";

import {
  useAgents,
  useDistribution,
  useExport,
  useSummary,
  useTrend,
} from "@/components/analytics/hooks";
import { useStaffCategories } from "@/components/inbox/hooks";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  type AnalyticsScope,
  change,
  type Dimension,
  type Direction,
  type ExportReport,
  formatCount,
  formatMedian,
  formatRate,
  formatSeconds,
  type Granularity,
  lastDays,
  localToday,
  PRESETS,
  type Priority,
  rangeProblem,
  rowLabel,
  type TrendMetric,
} from "@/lib/analytics/api";
import type { AnalyticsMetrics, AnalyticsSummary } from "@/lib/api/types";

const PRIORITIES: Priority[] = ["low", "medium", "high", "critical"];
const DIMENSIONS: { value: Dimension; label: string }[] = [
  { value: "category", label: "Category" },
  { value: "priority", label: "Priority" },
  { value: "status", label: "Status now" },
  { value: "sentiment", label: "Sentiment" },
];

export function AnalyticsDashboard({ today = localToday() }: { today?: string }) {
  const initial = lastDays(today, 30);
  const [from, setFrom] = useState(initial.from);
  const [to, setTo] = useState(initial.to);
  const [categoryId, setCategoryId] = useState("");
  const [priority, setPriority] = useState<Priority | "">("");
  const [agentId, setAgentId] = useState("");
  const problem = rangeProblem(from, to);
  const [applied, setApplied] = useState(initial);
  // Dates take effect once valid; an invalid pair keeps the last valid period on screen.
  if (!problem && (applied.from !== from || applied.to !== to)) setApplied({ from, to });

  const scope: AnalyticsScope = useMemo(
    () => ({
      ...applied,
      categoryId: categoryId || undefined,
      priority: priority || undefined,
      agentId: agentId || undefined,
    }),
    [applied, categoryId, priority, agentId],
  );
  const unfiltered = useMemo(() => ({ ...applied }), [applied]);
  const staff = useAgents(unfiltered, true); // the agent filter's choices: every staff member
  const categories = useStaffCategories();
  const exporter = useExport();

  function exportReport(report: ExportReport, extra?: Record<string, string>) {
    exporter.mutate({ scope, report, extra });
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Analytics</h1>
          <p className="text-sm text-muted-foreground">
            Days in your organisation&apos;s timezone. Each figure is compared with the previous
            period of the same length.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => exportReport("summary")}>
            <Download aria-hidden /> Summary CSV
          </Button>
          <Button variant="outline" size="sm" onClick={() => exportReport("agents")}>
            <Download aria-hidden /> Agents CSV
          </Button>
        </div>
      </div>
      {exporter.isError && (
        <Alert variant="destructive">
          <AlertDescription>The export failed. Please try again.</AlertDescription>
        </Alert>
      )}

      <Filters
        from={from}
        to={to}
        problem={problem}
        onDates={(f, t) => {
          setFrom(f);
          setTo(t);
        }}
        onPreset={(days) => {
          const range = lastDays(today, days);
          setFrom(range.from);
          setTo(range.to);
        }}
        categoryId={categoryId}
        onCategory={setCategoryId}
        categories={(categories.data ?? []).map((c) => ({ id: c.id, name: c.name }))}
        priority={priority}
        onPriority={setPriority}
        agentId={agentId}
        onAgent={setAgentId}
        agents={(staff.data?.rows ?? []).map((r) => ({ id: r.user_id, name: r.full_name }))}
      />

      <Kpis scope={scope} />
      <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
        <TrendCard scope={scope} onExport={(extra) => exportReport("trends", extra)} />
        <BreakdownCard scope={scope} onExport={(extra) => exportReport("distribution", extra)} />
      </div>
      <AgentsCard scope={scope} />
    </div>
  );
}

// ------------------------------------------------------------------------------------- filters

function Filters(props: {
  from: string;
  to: string;
  problem: string | null;
  onDates: (from: string, to: string) => void;
  onPreset: (days: number) => void;
  categoryId: string;
  onCategory: (id: string) => void;
  categories: { id: string; name: string }[];
  priority: Priority | "";
  onPriority: (p: Priority | "") => void;
  agentId: string;
  onAgent: (id: string) => void;
  agents: { id: string; name: string }[];
}) {
  const ids = { from: useId(), to: useId(), cat: useId(), pri: useId(), agent: useId() };
  return (
    <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Filters">
      <div className="flex gap-1" role="group" aria-label="Period">
        {PRESETS.map((days) => (
          <Button key={days} variant="outline" size="sm" onClick={() => props.onPreset(days)}>
            Last {days} days
          </Button>
        ))}
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={ids.from} className="text-xs font-medium text-muted-foreground">
          From
        </label>
        <Input
          id={ids.from}
          type="date"
          value={props.from}
          aria-invalid={props.problem ? true : undefined}
          onChange={(e) => props.onDates(e.target.value, props.to)}
        />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={ids.to} className="text-xs font-medium text-muted-foreground">
          To
        </label>
        <Input
          id={ids.to}
          type="date"
          value={props.to}
          aria-invalid={props.problem ? true : undefined}
          onChange={(e) => props.onDates(props.from, e.target.value)}
        />
      </div>
      <Select id={ids.cat} label="Category" value={props.categoryId} onChange={props.onCategory}>
        <option value="">All categories</option>
        {props.categories.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </Select>
      <Select
        id={ids.pri}
        label="Priority"
        value={props.priority}
        onChange={(v) => props.onPriority(v as Priority | "")}
      >
        <option value="">All priorities</option>
        {PRIORITIES.map((p) => (
          <option key={p} value={p}>
            {rowLabel("priority", p, p)}
          </option>
        ))}
      </Select>
      <Select id={ids.agent} label="Agent" value={props.agentId} onChange={props.onAgent}>
        <option value="">All agents</option>
        {props.agents.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </Select>
      {props.problem && (
        <p role="alert" className="w-full text-xs text-destructive">
          {props.problem}
        </p>
      )}
    </div>
  );
}

function Select(props: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={props.id} className="text-xs font-medium text-muted-foreground">
        {props.label}
      </label>
      <NativeSelect
        id={props.id}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
      >
        {props.children}
      </NativeSelect>
    </div>
  );
}

// ---------------------------------------------------------------------------------------- KPIs

type Tile = {
  label: string;
  value: string;
  current: number | null;
  previous: number | null;
  /** Whether a rise is good news (true), bad news (false), or neither (null). */
  upIsGood: boolean | null;
  note?: string;
};

function tiles(summary: AnalyticsSummary): Tile[] {
  const c: AnalyticsMetrics = summary.current;
  const p: AnalyticsMetrics = summary.previous;
  return [
    {
      label: "Tickets created",
      value: formatCount(c.total_tickets),
      current: c.total_tickets,
      previous: p.total_tickets,
      upIsGood: null,
    },
    {
      label: "Resolved",
      value: formatCount(c.resolved_tickets),
      current: c.resolved_tickets,
      previous: p.resolved_tickets,
      upIsGood: true,
    },
    {
      label: "Resolution rate",
      value: formatRate(c.resolution_rate),
      current: c.resolution_rate.value,
      previous: p.resolution_rate.value,
      upIsGood: true,
      note: `${c.resolution_rate.numerator} of ${c.resolution_rate.denominator} created`,
    },
    {
      label: "First response (median)",
      value: formatMedian(c.first_response_time),
      current: c.first_response_time.median_seconds,
      previous: p.first_response_time.median_seconds,
      upIsGood: false,
      note: `mean ${formatSeconds(c.first_response_time.mean_seconds)} · ${c.unanswered_tickets} unanswered`,
    },
    {
      label: "Resolution time (median)",
      value: formatMedian(c.resolution_time),
      current: c.resolution_time.median_seconds,
      previous: p.resolution_time.median_seconds,
      upIsGood: false,
      note: `mean ${formatSeconds(c.resolution_time.mean_seconds)}`,
    },
    {
      label: "Escalation rate",
      value: formatRate(c.escalation_rate),
      current: c.escalation_rate.value,
      previous: p.escalation_rate.value,
      upIsGood: false,
    },
    {
      label: "Reopen rate",
      value: formatRate(c.reopen_rate),
      current: c.reopen_rate.value,
      previous: p.reopen_rate.value,
      upIsGood: false,
    },
    {
      label: "CSAT (rated 4–5)",
      value: formatRate({ value: c.csat.satisfied_rate }),
      current: c.csat.satisfied_rate,
      previous: p.csat.satisfied_rate,
      upIsGood: true,
      note:
        c.csat.responses === 0
          ? "no ratings"
          : `mean ${c.csat.mean_rating?.toFixed(1)} from ${c.csat.responses} ratings`,
    },
  ];
}

/** D-P9T2-2: the share of SLA targets due in the period that were met, per target. */
function SlaTile({ sla }: { sla: AnalyticsSummary["sla"] }) {
  if (!sla.available || !sla.first_response || !sla.resolution) {
    return (
      <Card size="sm">
        <CardContent className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">SLA compliance</span>
          <span className="text-base font-medium">Not configured</span>
          <span className="text-xs text-muted-foreground">
            Measured once SLA policies are set up.
          </span>
        </CardContent>
      </Card>
    );
  }
  const rows = [
    ["First response", sla.first_response],
    ["Resolution", sla.resolution],
  ] as const;
  return (
    <Card size="sm">
      <CardContent className="flex flex-col gap-1">
        <span className="text-xs text-muted-foreground">SLA compliance</span>
        {rows.map(([name, rate]) => (
          <span key={name} className="flex items-baseline justify-between gap-2 text-sm">
            <span>{name}</span>
            <span className="font-semibold tabular-nums">{formatRate(rate)}</span>
          </span>
        ))}
        <span className="text-xs text-muted-foreground">
          met of {sla.first_response.denominator} / {sla.resolution.denominator} due
        </span>
      </CardContent>
    </Card>
  );
}

function slaCell(sla: AnalyticsSummary["sla"]): string {
  if (!sla.available || !sla.first_response || !sla.resolution) return "Not set up";
  if (sla.first_response.denominator === 0 && sla.resolution.denominator === 0) return "–";
  return `${formatRate(sla.first_response)} / ${formatRate(sla.resolution)}`;
}

function Kpis({ scope }: { scope: AnalyticsScope }) {
  const summary = useSummary(scope, true);
  if (summary.isError) return <LoadError what="the figures" />;
  const data = summary.data;
  return (
    <section aria-label="Key figures" className="grid grid-cols-2 gap-3 lg:grid-cols-5">
      {data ? (
        <>
          {tiles(data).map((tile) => (
            <StatTile key={tile.label} tile={tile} />
          ))}
          <Card size="sm">
            <CardContent className="flex flex-col gap-1">
              <span className="text-xs text-muted-foreground">Open now</span>
              <span className="text-2xl font-semibold">
                {formatCount(data.current.open_tickets)}
              </span>
              <span className="text-xs text-muted-foreground">all open tickets, any date</span>
            </CardContent>
          </Card>
          <SlaTile sla={data.sla} />
        </>
      ) : (
        Array.from({ length: 10 }, (_, i) => (
          <Card key={i} size="sm" aria-hidden>
            <CardContent className="h-16 animate-pulse rounded bg-muted" />
          </Card>
        ))
      )}
    </section>
  );
}

const ICONS: Record<Direction, typeof ArrowUp | null> = {
  up: ArrowUp,
  down: ArrowDown,
  flat: Minus,
  none: null,
};

function StatTile({ tile }: { tile: Tile }) {
  const delta = change(tile.current, tile.previous);
  const Icon = ICONS[delta.direction];
  const good =
    tile.upIsGood === null || delta.direction === "flat" || delta.direction === "none"
      ? null
      : (delta.direction === "up") === tile.upIsGood;
  const tone =
    good === null
      ? "text-muted-foreground"
      : good
        ? "text-emerald-700 dark:text-emerald-400"
        : "text-red-700 dark:text-red-400";
  return (
    <Card size="sm">
      <CardContent className="flex flex-col gap-1">
        <span className="text-xs text-muted-foreground">{tile.label}</span>
        <span className="text-2xl font-semibold">{tile.value}</span>
        <span className={`flex items-center gap-1 text-xs ${tone}`}>
          {Icon && <Icon aria-hidden className="size-3" />}
          {delta.text}
          {delta.direction !== "none" && <span className="text-muted-foreground">vs previous</span>}
          {good !== null && <span className="sr-only">{good ? "(better)" : "(worse)"}</span>}
        </span>
        {tile.note && <span className="text-xs text-muted-foreground">{tile.note}</span>}
      </CardContent>
    </Card>
  );
}

// -------------------------------------------------------------------------------------- charts

function TrendCard({
  scope,
  onExport,
}: {
  scope: AnalyticsScope;
  onExport: (extra: Record<string, string>) => void;
}) {
  const [metric, setMetric] = useState<TrendMetric>("created");
  const [granularity, setGranularity] = useState<Granularity>("day");
  const trend = useTrend(scope, metric, granularity, true);
  const ids = { metric: useId(), granularity: useId() };
  const points = trend.data?.points ?? [];
  const title = metric === "created" ? "Tickets created" : "Tickets resolved";
  return (
    <Card>
      <CardHeader className="flex flex-wrap items-end justify-between gap-2">
        <CardTitle>
          {title} per {granularity}
        </CardTitle>
        <div className="flex items-end gap-2">
          <Select
            id={ids.metric}
            label="Show"
            value={metric}
            onChange={(v) => setMetric(v as TrendMetric)}
          >
            <option value="created">Created</option>
            <option value="resolved">Resolved (first time)</option>
          </Select>
          <Select
            id={ids.granularity}
            label="Per"
            value={granularity}
            onChange={(v) => setGranularity(v as Granularity)}
          >
            <option value="day">Day</option>
            <option value="month">Month</option>
          </Select>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Download ${title.toLowerCase()} as CSV`}
            onClick={() => onExport({ metric, granularity })}
          >
            <Download aria-hidden /> CSV
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {trend.isError ? (
          <LoadError what="the trend" />
        ) : !trend.data ? (
          <div className="h-48 animate-pulse rounded bg-muted" aria-hidden />
        ) : points.every((p) => p.count === 0) ? (
          <Empty />
        ) : (
          <ColumnChart
            label={`${title} per ${granularity}`}
            points={points.map((p) => ({
              key: p.bucket,
              label: bucketLabel(p.bucket, granularity),
              value: p.count,
            }))}
          />
        )}
      </CardContent>
    </Card>
  );
}

function bucketLabel(bucket: string, granularity: Granularity): string {
  const date = new Date(`${bucket}T00:00:00Z`);
  return date.toLocaleDateString("en-GB", {
    timeZone: "UTC",
    ...(granularity === "day"
      ? { day: "numeric", month: "short" }
      : { month: "short", year: "numeric" }),
  });
}

/** A clean axis maximum: 1, 2 or 5 times a power of ten, at least the data's maximum. */
export function niceMax(max: number): number {
  if (max <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(max));
  for (const step of [1, 2, 5, 10]) if (step * power >= max) return step * power;
  return 10 * power;
}

type Point = { key: string; label: string; value: number };

function ColumnChart({ label, points }: { label: string; points: Point[] }) {
  const [active, setActive] = useState<number | null>(null);
  const top = niceMax(Math.max(...points.map((p) => p.value)));
  const shown = active === null ? null : points[active];
  return (
    <figure className="flex flex-col gap-2">
      <div className="relative flex h-48 gap-2">
        <div className="flex flex-col justify-between text-right text-xs text-muted-foreground">
          <span>{formatCount(top)}</span>
          <span>{formatCount(top / 2)}</span>
          <span>0</span>
        </div>
        <div
          className="relative flex flex-1 items-end gap-0.5 border-b border-border"
          role="img"
          aria-label={`${label}: ${points.length} bars, highest ${formatCount(Math.max(...points.map((p) => p.value)))}. The table below lists every value.`}
          onMouseLeave={() => setActive(null)}
        >
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 top-0 border-t border-border/60"
          />
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 top-1/2 border-t border-border/60"
          />
          {points.map((point, index) => (
            <div
              key={point.key}
              className="flex h-full flex-1 items-end justify-center"
              onMouseEnter={() => setActive(index)}
              data-testid="column"
            >
              <div
                className="w-full max-w-6 rounded-t-[4px] bg-chart-series transition-opacity"
                style={{
                  height: `${(point.value / top) * 100}%`,
                  opacity: active === null || active === index ? 1 : 0.45,
                }}
              />
            </div>
          ))}
          {shown && active !== null && (
            <div
              role="status"
              className="pointer-events-none absolute top-1 z-10 -translate-x-1/2 rounded-md border bg-popover px-2 py-1 text-xs whitespace-nowrap shadow"
              // Above the hovered column, kept inside the plot near its edges.
              style={{
                left: `${Math.min(88, Math.max(12, ((active + 0.5) / points.length) * 100))}%`,
              }}
            >
              {shown.label}: <strong>{formatCount(shown.value)}</strong>
            </div>
          )}
        </div>
      </div>
      <div className="flex justify-between pl-8 text-xs text-muted-foreground">
        <span>{points[0]?.label}</span>
        <span>{points.at(-1)?.label}</span>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-xs text-muted-foreground">Show as a table</summary>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Period</TableHead>
              <TableHead className="text-right">Tickets</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {points.map((p) => (
              <TableRow key={p.key}>
                <TableCell>{p.label}</TableCell>
                <TableCell className="text-right tabular-nums">{p.value}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </details>
    </figure>
  );
}

function BreakdownCard({
  scope,
  onExport,
}: {
  scope: AnalyticsScope;
  onExport: (extra: Record<string, string>) => void;
}) {
  const [dimension, setDimension] = useState<Dimension>("category");
  const distribution = useDistribution(scope, dimension, true);
  const id = useId();
  const rows = distribution.data?.rows ?? [];
  const total = rows.reduce((sum, r) => sum + r.count, 0);
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <Card>
      <CardHeader className="flex flex-wrap items-end justify-between gap-2">
        <CardTitle>
          Tickets created by {dimension === "status" ? "status now" : dimension}
        </CardTitle>
        <div className="flex items-end gap-2">
          <Select
            id={id}
            label="Break down by"
            value={dimension}
            onChange={(v) => setDimension(v as Dimension)}
          >
            {DIMENSIONS.map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </Select>
          <Button
            variant="ghost"
            size="sm"
            aria-label="Download the breakdown as CSV"
            onClick={() => onExport({ dimension })}
          >
            <Download aria-hidden /> CSV
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {distribution.isError ? (
          <LoadError what="the breakdown" />
        ) : !distribution.data ? (
          <div className="h-48 animate-pulse rounded bg-muted" aria-hidden />
        ) : total === 0 ? (
          <Empty />
        ) : (
          <ul className="flex flex-col gap-2" aria-label="Breakdown">
            {rows.map((row) => {
              const share = Math.round((row.count / total) * 100);
              const name = rowLabel(dimension, row.key, row.label);
              return (
                <li
                  key={row.key}
                  className="group grid grid-cols-[minmax(6rem,10rem)_1fr_3rem] items-center gap-2 text-sm"
                  title={`${name}: ${row.count} tickets (${share}%)`}
                >
                  <span className="truncate">{name}</span>
                  <span className="h-3">
                    <span
                      className="block h-3 rounded-r-[4px] bg-chart-series group-hover:opacity-80"
                      style={{ width: `${(row.count / max) * 100}%` }}
                    />
                  </span>
                  <span className="text-right tabular-nums">
                    {row.count}
                    <span className="sr-only"> tickets, {share}%</span>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {dimension === "sentiment" && (
          <p className="mt-3 text-xs text-muted-foreground">
            Sentiment comes from the model&apos;s latest analysis of each ticket.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

// ----------------------------------------------------------------------------------- agent table

function AgentsCard({ scope }: { scope: AnalyticsScope }) {
  const agents = useAgents(scope, true);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Agents</CardTitle>
      </CardHeader>
      <CardContent>
        {agents.isError ? (
          <LoadError what="the agent table" />
        ) : !agents.data ? (
          <div className="h-32 animate-pulse rounded bg-muted" aria-hidden />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Agent</TableHead>
                <TableHead className="text-right">Assigned</TableHead>
                <TableHead className="text-right">Resolved</TableHead>
                <TableHead className="text-right">First response (median)</TableHead>
                <TableHead className="text-right">Resolution (median)</TableHead>
                <TableHead className="text-right">CSAT</TableHead>
                <TableHead className="text-right">
                  SLA met <span className="font-normal">(response / resolution)</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {agents.data.rows.map((row) => (
                <TableRow key={row.user_id}>
                  <TableCell>
                    {row.full_name}
                    {!row.active && <span className="text-muted-foreground"> (disabled)</span>}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{row.assigned}</TableCell>
                  <TableCell className="text-right tabular-nums">{row.resolved}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMedian(row.first_response_time)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatMedian(row.resolution_time)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {row.csat.responses === 0
                      ? "–"
                      : `${formatRate({ value: row.csat.satisfied_rate })} (${row.csat.responses})`}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{slaCell(row.sla)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function Empty() {
  return (
    <p className="py-10 text-center text-sm text-muted-foreground">No tickets in this period.</p>
  );
}

function LoadError({ what }: { what: string }) {
  return (
    <Alert variant="destructive">
      <AlertDescription>Could not load {what}. Please try again.</AlertDescription>
    </Alert>
  );
}
