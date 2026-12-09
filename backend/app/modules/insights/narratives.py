"""Template narratives for insights (P10; FR-9.5 template part, AI_ML_STRATEGY.md §3.6).

Every number in a narrative is formatted from the finding's own values, so it can be checked
against the evidence. AI rephrasing (FR-9.5 ENH) is deferred.
"""

from app.modules.insights.detectors import Finding


def _hours(seconds: float) -> str:
    hours = seconds / 3600
    if hours < 48:
        return f"{hours:.1f} hours"
    return f"{hours / 24:.1f} days"


def narrative(finding: Finding, scope: str | None) -> str:
    """``scope`` is the category name, or None for all tickets."""
    end = finding.windows.current_end.isoformat()
    subject = f"{scope} tickets" if scope else "Tickets"
    ev = finding.evidence
    if finding.insight_type == "volume_spike":
        ratio = f"{ev['ratio']:.1f} times " if ev.get("ratio") else ""
        return (
            f"{subject} rose to {finding.current_value:.0f} in the 7 days to {end}, "
            f"{ratio}the previous 28-day weekly average of {finding.baseline_value:.1f} "
            f"(z = {finding.score:.1f})."
        )
    if finding.insight_type == "sentiment_shift":
        on = f" on {scope} tickets" if scope else ""
        return (
            f"Negative sentiment{on} rose to {finding.current_value * 100:.0f}% in the 7 days to "
            f"{end} ({ev['current_negative']} of {ev['current_analysed']} analysed), from "
            f"{finding.baseline_value * 100:.0f}% over the previous 28 days "
            f"(z = {finding.score:.1f})."
        )
    if finding.insight_type == "resolution_time_increase":
        return (
            f"{subject} took a median {_hours(finding.current_value)} to resolve in the 7 days to "
            f"{end}, up from {_hours(finding.baseline_value)} over the previous 28 days "
            f"(median of daily medians; Mann-Whitney p = {ev['p_value']:.2g})."
        )
    raise ValueError(f"unknown insight type {finding.insight_type!r}")
