"""Sentiment experiment matrix, grids and selection rule (P5-T6, approved 2026-12-06).

**Frozen before any experiment ran** (committed on its own, ahead of the first training run).
Changing anything here after seeing results needs a new approval, and the report must say so.

Data: D8 GoEmotions, three sentiments by the authors' grouping (``labels.GOEMOTIONS_SENTIMENT``).
The train split is used for tuning (5-fold StratifiedGroupKFold, seed 42, rows with the same
prepared text in one group) and the final fit; the test split is scored **once**, after
selection.

Trained configs (all use ``prepare`` and the classifier's pipeline parts):

- S0 dummy (class prior): the floor.
- S1 ComplementNB, word 1–2.
- S2 LogReg, word 1–2.
- S3 LogReg, word 1–2 + char 3–5.

Selection rule: take the best LR (S2 or S3) by out-of-fold macro-F1; ship it unless S1 beats it
by more than ``LR_MARGIN`` (1.0 point), because LR gives usable probabilities. Ties inside a grid
keep the earlier grid point; an S2/S3 tie keeps S2 (smaller model). **The selected trained model
ships** (decision 2): the pretrained comparison never changes the choice.

Pretrained comparison P1: ``cardiffnlp/twitter-roberta-base-sentiment-latest`` at a pinned
revision, run offline only (optional ``pretrained`` dependency group), no tuning, on the raw
test text, scored once on the same rows.
"""

from ..classifier.configs import Config

SEED = 42
FOLDS = 5
LR_MARGIN = 0.01  # macro-F1, as a fraction: 1.0 point
LR_CONFIGS = ("S2", "S3")
NB_CONFIG = "S1"

CONFIGS: dict[str, Config] = {
    c.key: c
    for c in (
        Config("S0", "Dummy (class prior)", "none", "dummy", {}),
        Config("S1", "ComplementNB, word 1–2", "word", "cnb", {"alpha": (0.1, 0.3, 1.0)}),
        Config(
            "S2",
            "LogReg, word 1–2",
            "word",
            "lr",
            {"C": (0.3, 1.0, 3.0, 10.0), "min_df": (1, 2)},
        ),
        Config(
            "S3",
            "LogReg, word 1–2 + char 3–5",
            "word+char",
            "lr",
            {"C": (0.3, 1.0, 3.0, 10.0), "min_df": (1, 2)},
        ),
    )
}

PRETRAINED_MODEL = "cardiffnlp/twitter-roberta-base-sentiment-latest"
PRETRAINED_REVISION = "3216a57f2a0d9c45a2e6c20157c20c49fb4bf9c7"
PRETRAINED_BATCH = 32
PRETRAINED_MAX_TOKENS = 128


def select(oof_macro_f1: dict[str, float]) -> dict[str, object]:
    """Apply the frozen rule to out-of-fold macro-F1 per config (keys S1, S2, S3)."""
    best_lr = max(LR_CONFIGS, key=lambda k: (oof_macro_f1[k], -LR_CONFIGS.index(k)))
    lr, nb = oof_macro_f1[best_lr], oof_macro_f1[NB_CONFIG]
    # Rounded so that a difference of exactly 1.0 point is not "more than" it by float error.
    chosen = NB_CONFIG if round(nb - lr, 9) > LR_MARGIN else best_lr
    return {
        "best_lr": best_lr,
        "best_lr_macro_f1": lr,
        "nb_macro_f1": nb,
        "margin": LR_MARGIN,
        "nb_minus_lr": nb - lr,
        "selected": chosen,
    }
