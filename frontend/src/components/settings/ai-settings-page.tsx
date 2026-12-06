"use client";

/**
 * Settings → AI triage (P5-T8): whether the AI's category is applied automatically, and the
 * confidence below which a suggestion needs review. Off by default: the measured accuracy on
 * text unlike the training data is far lower (docs/MODEL_EVALUATION.md).
 *
 * P6-T3: possible-duplicate hints on similar tickets, on or off, and their similarity threshold.
 * The default (95%) is a starting point, not a validated value: the evaluation measured
 * similarity of intent on public datasets, not duplicate accuracy.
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
export const MIN_DUPLICATE_PERCENT = 70;
export const MAX_DUPLICATE_PERCENT = 99;

function percentProblem(value: string, min: number, max: number): string | undefined {
  const number = Number(value);
  return value.trim() === "" || !Number.isInteger(number) || number < min || number > max
    ? `Enter a whole number from ${min} to ${max}.`
    : undefined;
}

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
  const ids = {
    auto: useId(),
    threshold: useId(),
    thresholdError: useId(),
    hints: useId(),
    duplicate: useId(),
    duplicateError: useId(),
  };
  const [auto, setAuto] = useState(saved.auto_apply_ai_category);
  const [threshold, setThreshold] = useState(
    String(Math.round(saved.ai_confidence_threshold * 100)),
  );
  const [hints, setHints] = useState(saved.duplicate_suggestions_enabled);
  const [duplicate, setDuplicate] = useState(String(Math.round(saved.duplicate_threshold * 100)));
  const [done, setDone] = useState(false);

  const thresholdError = percentProblem(threshold, MIN_THRESHOLD_PERCENT, MAX_THRESHOLD_PERCENT);
  const duplicateError = percentProblem(duplicate, MIN_DUPLICATE_PERCENT, MAX_DUPLICATE_PERCENT);

  function submit(event: FormEvent) {
    event.preventDefault();
    setDone(false);
    if (thresholdError || duplicateError) return;
    update.mutate(
      {
        auto_apply_ai_category: auto,
        ai_confidence_threshold: Number(threshold) / 100,
        duplicate_suggestions_enabled: hints,
        duplicate_threshold: Number(duplicate) / 100,
      },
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
      <fieldset className="flex flex-col gap-3 border-t pt-4">
        <legend className="sr-only">Similar tickets</legend>
        <h3 className="text-sm font-semibold">Similar tickets</h3>
        <div className="flex items-start gap-2">
          <input
            id={ids.hints}
            type="checkbox"
            className="mt-1 size-4"
            checked={hints}
            onChange={(event) => setHints(event.target.checked)}
          />
          <div className="flex flex-col gap-0.5">
            <label htmlFor={ids.hints} className="text-sm font-medium">
              Show &ldquo;Possible duplicate&rdquo; hints
            </label>
            <p className="text-xs text-muted-foreground">
              Agents always see the five most similar tickets. A hint only marks the closest ones;
              linking them always needs an agent&apos;s confirmation.
            </p>
          </div>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.duplicate} className="text-sm font-medium">
            Possible-duplicate similarity (%)
          </label>
          <Input
            id={ids.duplicate}
            inputMode="numeric"
            className="w-24"
            value={duplicate}
            disabled={!hints}
            aria-invalid={duplicateError ? true : undefined}
            aria-describedby={duplicateError ? ids.duplicateError : undefined}
            onChange={(event) => setDuplicate(event.target.value)}
          />
          <p className="text-xs text-muted-foreground" data-testid="duplicate-threshold-help">
            Default 95. This is a starting point, not a validated value: it comes from an evaluation
            of similar <em>intent</em> on public datasets, not of real duplicates. Raise it if hints
            are often wrong; lower it if duplicates are missed.
          </p>
          <FieldMessage id={ids.duplicateError} message={duplicateError} />
        </div>
      </fieldset>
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
