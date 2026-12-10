"use client";

/**
 * Notifications bell (P4-T4, FR-2.13; UI spec §2.3 top bar): the unread count, kept fresh by a
 * light poll (every 30 s and on window focus; no push channel), and a list of the latest
 * notifications when opened. Opening one marks it read and goes to its ticket.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useApi } from "@/components/data/query-provider";
import { ErrorState } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverHeader,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover";
import type { NotificationOut } from "@/lib/api/types";
import { notificationsApi } from "@/lib/notifications/api";
import { notificationLead, timeAgo, unreadBadge } from "@/lib/notifications/format";
import { cn } from "@/lib/utils";

export const POLL_MS = 30_000;

export const notificationKeys = {
  all: ["notifications"] as const,
  unread: () => [...notificationKeys.all, "unread"] as const,
  list: () => [...notificationKeys.all, "list"] as const,
};

export function NotificationBell() {
  const api = useApi();
  const queries = useQueryClient();
  const [open, setOpen] = useState(false);
  const count = useQuery({
    queryKey: notificationKeys.unread(),
    queryFn: () => notificationsApi.unreadCount(api),
    refetchInterval: POLL_MS,
  });
  const list = useQuery({
    queryKey: notificationKeys.list(),
    queryFn: () => notificationsApi.list(api),
    enabled: open,
    staleTime: 0,
  });
  const markRead = useMutation({
    mutationFn: (which: readonly string[] | "all") => notificationsApi.markRead(api, which),
    onSuccess(result) {
      queries.setQueryData(notificationKeys.unread(), result);
      void queries.invalidateQueries({ queryKey: notificationKeys.list() });
    },
  });

  const unread = count.data?.unread ?? 0;
  const badge = unreadBadge(unread);
  const label = unread > 0 ? `Notifications, ${unread} unread` : "Notifications";

  function openChange(next: boolean) {
    setOpen(next);
    // Opening also refreshes the count, so the badge and the list agree.
    if (next) void count.refetch();
  }

  function opened(notification: NotificationOut) {
    if (notification.read_at === null) markRead.mutate([notification.id]);
    setOpen(false);
  }

  return (
    <Popover open={open} onOpenChange={openChange}>
      <PopoverTrigger
        render={<Button variant="ghost" size="icon" className="relative" aria-label={label} />}
      >
        <Bell aria-hidden="true" />
        {badge && (
          <span
            aria-hidden="true"
            data-testid="unread-badge"
            className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-none font-semibold text-primary-foreground tabular-nums"
          >
            {badge}
          </span>
        )}
      </PopoverTrigger>
      <PopoverContent align="end" className="w-[min(22rem,calc(100vw-1rem))] gap-2 p-0">
        <PopoverHeader className="flex flex-row items-center justify-between gap-2 border-b px-3 py-2">
          <PopoverTitle className="text-sm font-semibold">Notifications</PopoverTitle>
          <Button
            variant="ghost"
            size="sm"
            disabled={unread === 0 || markRead.isPending}
            onClick={() => markRead.mutate("all")}
          >
            <CheckCheck aria-hidden="true" /> Mark all read
          </Button>
        </PopoverHeader>
        <div className="max-h-[min(24rem,70vh)] overflow-y-auto px-1 pb-1">
          {list.isPending ? (
            <div
              role="status"
              aria-busy
              aria-label="Loading notifications"
              className="flex flex-col gap-2 p-2"
            >
              <div className="h-10 animate-pulse rounded-md bg-muted" />
              <div className="h-10 animate-pulse rounded-md bg-muted" />
            </div>
          ) : list.isError ? (
            <div className="p-2">
              <ErrorState
                error={list.error}
                title="Could not load notifications"
                onRetry={() => void list.refetch()}
              />
            </div>
          ) : list.data.items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted-foreground">
              No notifications yet. Assignments, customer replies and escalations show up here.
            </p>
          ) : (
            <ul aria-label="Notifications" className="flex flex-col">
              {list.data.items.map((notification) => (
                <li key={notification.id}>
                  <NotificationLink notification={notification} onOpen={opened} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function NotificationLink({
  notification,
  onOpen,
}: {
  notification: NotificationOut;
  onOpen: (notification: NotificationOut) => void;
}) {
  const isUnread = notification.read_at === null;
  return (
    <Link
      href={`/app/tickets/${notification.ticket_id}`}
      onClick={() => onOpen(notification)}
      data-testid="notification"
      data-unread={isUnread || undefined}
      className="flex items-start gap-2 rounded-md px-2 py-2 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      <span
        aria-hidden="true"
        className={cn(
          "mt-1.5 size-2 shrink-0 rounded-full",
          isUnread ? "bg-primary" : "bg-transparent",
        )}
      />
      <span className="flex min-w-0 flex-col">
        <span className={cn("text-sm break-words", isUnread && "font-medium")}>
          {isUnread && <span className="sr-only">Unread: </span>}
          {notificationLead(notification)}{" "}
          <span className="whitespace-nowrap">{notification.reference}</span>
        </span>
        <time dateTime={notification.created_at} className="text-xs text-muted-foreground">
          {timeAgo(notification.created_at)}
        </time>
      </span>
    </Link>
  );
}
