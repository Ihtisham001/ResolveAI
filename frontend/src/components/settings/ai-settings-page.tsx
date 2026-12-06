"use client";

/**
 * Settings → AI triage (P5-T8): whether the AI's category is applied automatically, and the
 * confidence below which a suggestion needs review. Off by default: the measured accuracy on
 * text unlike the training data is far lower (docs/MODEL_EVALUATION.md).
 */

import { type FormEvent, useId, useState } from "react";

import { ErrorState, FieldMessage, FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { AiSettings } from "@/lib/api/types";

import { useAiSettings, useUpdateAiSettings } from "./hooks";
import { RowsSkeleton } from "./team-page";

export const MIN_THRESHOLD_PERCENT = 50;
export const MAX_THRESHOLD_PERCENT = 99;

export function AiSettingsPage() {
  const settings = useAiSettings();
  return (
    <section aria-labelledby="ai-settings-heading" className="flex max-w-xl flex-col gap-3">
      <div>
        <h2 id="ai-settings-heading" className="text-lg font-semibold">
          AI triage
        </h2>
        <p className="text-sm text-muted-foreground">
          Every new ticket gets a suggested category and a sentiment. Suggestions stay suggestions
          unless you turn on automatic categories.
        </p>
      </div>
      {settings.isPending ? (
        <RowsSkeleton label="Loading AI settings" />
      ) : settings.isError ? (
        <ErrorState
          error={settings.error}
          title="Could not load the AI settings"
          onRetry={() => void settings.refetch()}
        />
      ) : (
        <SettingsForm key={JSON.stringify(settings.data)} saved={settings.data} />
      )}
    </section>
  );
}

function SettingsForm({ saved }: { saved: AiSettings }) {
  const update = useUpdateAiSettings();
  const ids = { auto: useId(), threshold: useId(), thresholdError: useId() };
  const [auto, setAuto] = useState(saved.auto_apply_ai_category);
  const [threshold, setThreshold] = useState(
    String(Math.round(saved.ai_confidence_threshold * 100)),
  );
  const [done, setDone] = useState(false);

  const percent = Number(threshold);
  const thresholdError =
    threshold.trim() === "" ||
    !Number.isInteger(percent) ||
    percent < MIN_THRESHOLD_PERCENT ||
    percent > MAX_THRESHOLD_PERCENT
      ? `Enter a whole number from ${MIN_THRESHOLD_PERCENT} to ${MAX_THRESHOLD_PERCENT}.`
      : undefined;

  function submit(event: FormEvent) {
    event.preventDefault();
    setDone(false);
    if (thresholdError) return;
    update.mutate(
      { auto_apply_ai_category: auto, ai_confidence_threshold: percent / 100 },
      { onSuccess: () => setDone(true) },
    );
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4 rounded-xl border p-4">
      <div className="flex items-start gap-2">
        <input
          id={ids.auto}
          type="checkbox"
          className="mt-1 size-4"
          checked={auto}
          onChange={(event) => setAuto(event.target.checked)}
        />
        <div className="flex flex-col gap-0.5">
          <label htmlFor={ids.auto} className="text-sm font-medium">
            Set categories automatically
          </label>
          <p className="text-xs text-muted-foreground">
            Only for tickets without a category, and only at or above the threshold. Agents can
            change it afterwards; the history shows it was the AI.
          </p>
        </div>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={ids.threshold} className="text-sm font-medium">
          Confidence threshold (%)
        </label>
        <Input
          id={ids.threshold}
          inputMode="numeric"
          className="w-24"
          value={threshold}
          aria-invalid={thresholdError ? true : undefined}
          aria-describedby={thresholdError ? ids.thresholdError : undefined}
          onChange={(event) => setThreshold(event.target.value)}
        />
        <p className="text-xs text-muted-foreground">
          Below it, a suggestion is marked &ldquo;Needs review&rdquo; and never applied
          automatically. Default 60.
        </p>
        <FieldMessage id={ids.thresholdError} message={thresholdError} />
      </div>
      <div className="flex items-center gap-3">
        <Button type="submit" size="sm" disabled={update.isPending}>
          Save
        </Button>
        <p
          role="status"
          aria-live="polite"
          className="text-sm text-emerald-700 dark:text-emerald-300"
        >
          {done ? "Saved." : ""}
        </p>
      </div>
      {update.isError && <FormError error={update.error} fallback="The settings were not saved." />}
    </form>
  );
}
