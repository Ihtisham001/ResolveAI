"""Organisation settings for similar tickets (P6-T3), stored in ``organizations.settings``.

* ``duplicate_threshold``: cosine similarity at or above which a similar ticket is shown as a
  *possible duplicate*. The default, 0.95, is a **starting point, not a validated value**: P6-T2
  chose 0.957 on ABCD dev for *intent* similarity (precision 0.85 at 0.2% recall), which says
  nothing measured about real duplicates. Organisations should adjust it.
* ``duplicate_suggestions_enabled``: show possible-duplicate hints at all (default on). The
  top-K similar list is shown either way.
"""

from typing import Any

THRESHOLD_SETTING = "duplicate_threshold"
ENABLED_SETTING = "duplicate_suggestions_enabled"
DEFAULT_THRESHOLD = 0.95
MIN_THRESHOLD, MAX_THRESHOLD = 0.70, 0.99


def duplicate_threshold(settings: dict[str, Any]) -> float:
    value = settings.get(THRESHOLD_SETTING)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return DEFAULT_THRESHOLD
    if MIN_THRESHOLD <= value <= MAX_THRESHOLD:
        return float(value)
    return DEFAULT_THRESHOLD


def suggestions_enabled(settings: dict[str, Any]) -> bool:
    return settings.get(ENABLED_SETTING) is not False
