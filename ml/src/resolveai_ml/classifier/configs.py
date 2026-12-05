"""Experiment matrix, tuning grids and the model-selection rule (P5-T5, approved 2026-12-06).

**Frozen before any experiment ran** (committed on its own, ahead of the first training run).
Changing anything here after seeing results would make the comparison meaningless: a change
needs a new approval and the report must say so.

Configs (C0–C4) × regimes (R1, R2):

- R1: D1 train rows only (6 categories); comparison only, never shipped.
- R2: D1 train + D7 train rows (8 categories); the shipping regime, chosen in advance.

Tuning runs on R2 only, scored by out-of-fold macro-F1 of a 5-fold StratifiedGroupKFold
(seed 42, groups = the P5-T4 near-duplicate groups); R1 reuses R2's parameters.

Selection rule: among the eligible configs (C2, C3, C4), take the best LR (C2 or C3) and C4 by R2
out-of-fold macro-F1. Ship the LR unless C4 beats it by more than ``LR_MARGIN`` (1.0 point); a
shipped LinearSVC is wrapped in ``CalibratedClassifierCV`` with group-aware folds. Ties inside a
grid keep the earlier grid point; a tie between C2 and C3 keeps C2 (smaller model).
"""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import product
from typing import Any

SEED = 42
FOLDS = 5
LR_MARGIN = 0.01  # macro-F1, as a fraction: 1.0 point
ELIGIBLE = ("C2", "C3", "C4")
LR_CONFIGS = ("C2", "C3")
SVM_CONFIG = "C4"
REGIMES = {"R1": ("d1",), "R2": ("d1", "d7")}
SHIPPING_REGIME = "R2"
CALIBRATION = "sigmoid"  # Platt scaling: a few parameters per class, fine with small folds


@dataclass(frozen=True)
class Config:
    key: str
    name: str
    features: str  # "none" | "word" | "word+char"
    classifier: str  # "dummy" | "cnb" | "lr" | "svm"
    grid: dict[str, tuple[Any, ...]]

    def points(self) -> Iterator[dict[str, Any]]:
        """Grid points in a fixed order (the order breaks ties)."""
        keys = list(self.grid)
        for values in product(*(self.grid[k] for k in keys)):
            yield dict(zip(keys, values, strict=True))


CONFIGS: dict[str, Config] = {
    c.key: c
    for c in (
        Config("C0", "Dummy (class prior)", "none", "dummy", {}),
        Config("C1", "ComplementNB, word 1–2", "word", "cnb", {"alpha": (0.1, 0.3, 1.0)}),
        Config(
            "C2",
            "LogReg, word 1–2",
            "word",
            "lr",
            {"C": (0.3, 1.0, 3.0, 10.0), "min_df": (1, 2)},
        ),
        Config(
            "C3",
            "LogReg, word 1–2 + char 3–5",
            "word+char",
            "lr",
            {"C": (0.3, 1.0, 3.0, 10.0), "min_df": (1, 2)},
        ),
        Config(
            "C4", "LinearSVC, word 1–2 + char 3–5", "word+char", "svm", {"C": (0.1, 0.3, 1.0, 3.0)}
        ),
    )
}

# Parameters a config does not tune. min_df is tuned for LR only (approved grids); NB and SVM
# use 2, the value that keeps the vocabulary (and the artifact) smaller.
DEFAULT_MIN_DF = 2


def select(oof_macro_f1: dict[str, float]) -> dict[str, Any]:
    """Apply the frozen rule to R2 out-of-fold macro-F1 per config (keys C2, C3, C4)."""
    best_lr = max(LR_CONFIGS, key=lambda k: (oof_macro_f1[k], -LR_CONFIGS.index(k)))
    svm = oof_macro_f1[SVM_CONFIG]
    lr = oof_macro_f1[best_lr]
    # Rounded so that a difference of exactly 1.0 point is not "more than" it by float error.
    chosen = SVM_CONFIG if round(svm - lr, 9) > LR_MARGIN else best_lr
    return {
        "best_lr": best_lr,
        "best_lr_macro_f1": lr,
        "svm_macro_f1": svm,
        "margin": LR_MARGIN,
        "svm_minus_lr": svm - lr,
        "selected": chosen,
        "calibrated": chosen == SVM_CONFIG,
    }
