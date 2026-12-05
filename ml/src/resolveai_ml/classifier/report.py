"""EVAL_REPORT.md, MODEL_CARD.md, stats.json and figures from one training run's stats.

Every number in both documents comes from stats.json; nothing is typed by hand.
"""

import json
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ..labels import CATEGORIES
from .configs import CONFIGS, ELIGIBLE, REGIMES, SHIPPING_REGIME

SHORT = {
    "payment_issues": "payment",
    "delivery_issues": "delivery",
    "refund_requests": "refund",
    "account_access": "account",
    "subscription_issues": "subscr.",
    "general_enquiries": "general",
    "technical_problems": "technical",
    "product_complaints": "product",
}
ATTRIBUTION = (
    "D1: Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual Assistants, "
    "© Bitext, CDLA-Sharing-1.0. D7: Action-Based Conversations Dataset (ABCD), Copyright (c) "
    "2021 ASAPP Research, MIT. D6: BANKING77, PolyAI, CC BY 4.0 (Casanueva et al. 2020). "
    "Reports contain aggregate figures and model n-gram features only."
)
SET_NAMES = {"abcd": "ABCD dev + test", "banking77": "BANKING77 (mapped subset)"}
SUBSET_NAMES = {
    "all": "all rows",
    "provisional_map": "provisional-map subflows only",
    "not_near_duplicate": "no near-duplicate in training",
}


def current_heldout(stats: dict[str, Any], heldout: dict[str, Any] | None) -> dict[str, Any] | None:
    """Held-out results count only for the artifacts this stats.json describes."""
    if not heldout:
        return None
    same = all(
        heldout["artifacts"][r]["sha256"] == stats["artifacts"][r]["sha256"]
        for r in heldout["artifacts"]
    )
    return heldout if same else None


def _at(result: dict[str, Any], threshold: float) -> dict[str, float]:
    return next(c for c in result["coverage"] if abs(c["threshold"] - threshold) < 1e-9)


def _unreachable(result: dict[str, Any]) -> str:
    stray = sum(c["predicted"] for c in result["per_class"].values() if c["support"] == 0)
    return f"{stray:,} ({_pct(stray / result['n'])})"


def _heldout_section(heldout: dict[str, Any] | None) -> list[str]:
    if heldout is None:
        return [
            "## 6. Held-out evaluation (pending)",
            "",
            "Run `python -m resolveai_ml.classifier evaluate` for the artifacts above (ABCD "
            "dev + test and the BANKING77 mapped subset; see AI_ML_STRATEGY §2.5).",
            "",
        ]
    d = heldout["data"]
    threshold = heldout["threshold"]
    rows = []
    for name in ("abcd", "banking77"):
        for subset in heldout["results"]["R2"][name]:
            r2 = heldout["results"]["R2"][name][subset]
            r1 = heldout["results"]["R1"][name][subset]
            cov = _at(r2, threshold)
            rows.append(
                [
                    f"{SET_NAMES[name]}: {SUBSET_NAMES[subset]}",
                    f"{r2['n']:,}",
                    f"**{_f(r2['macro_f1'])}** [{_f(r2['macro_f1_ci95'][0])}–"
                    f"{_f(r2['macro_f1_ci95'][1])}]",
                    _f(r2["accuracy"]),
                    f"{_pct(cov['coverage'])} / {_f(cov['accuracy'])}",
                    _f(r2["reliability"]["ece"]),
                    _f(r1["macro_f1"]),
                ]
            )
    sim = heldout["similarity_to_training"]
    lines = [
        "## 6. Held-out evaluation (P5-T5 PR 2)",
        "",
        "The artifacts above, scored once with no refitting or tuning "
        "(`python -m resolveai_ml.classifier evaluate`; every number is in `heldout.json`). "
        "**There is no human-labelled gold set**: the owner deferred hand labelling "
        "(GOLD_SET.md), so no hand-labelled score or agreement figure exists. Neither set "
        "below was used for training, tuning, selection or the threshold, and no model output "
        "is used as a label.",
        "",
        f"- **ABCD dev + test** ({d['abcd']['rows']:,} of {d['abcd']['conversations']:,} "
        f"conversations; {d['abcd']['empty']} with no ticket text and {d['abcd']['unmapped']} "
        "unmapped left out). Labels: the scenario ABCD's authors gave each role-player, mapped by "
        "the training map, which was fixed before training. Same source and mapping as training, "
        "and a label is the scenario's intent rather than a reader's judgement: this measures "
        "generalisation to unseen conversations of a familiar source. "
        f"{d['abcd']['provisional_map_rows']:,} rows have subflows the provisional map already "
        "covered; the rest were decided by guide rules 3, 5 and 6.",
        f"- **BANKING77** ({d['banking77']['scored']:,} of {d['banking77']['rows']:,} test rows; "
        f"{d['banking77']['intents_mapped']} intents mapped to five categories). Labels: the "
        "dataset authors' human intent annotations, mapped by a map committed before this run. "
        "Banking, not e-commerce, and only five categories: an out-of-domain check, not the "
        "in-domain result. Macro-F1 averages over its five categories; predictions in the other "
        "three count as errors.",
        f"- Near-duplicates: rows whose best similarity to any training row is ≥ "
        f"{heldout['near_duplicate_at']} (TF-IDF character 3–5-grams): ABCD "
        f"{_pct(sim['abcd']['share_at_least_0.9'])}, BANKING77 "
        f"{_pct(sim['banking77']['share_at_least_0.9'])}.",
        "",
        _table(
            [
                "Set (R2, selected)",
                "Rows",
                "Macro-F1 [95% CI]",
                "Accuracy",
                f"Coverage / accuracy at {threshold:.2f}",
                "ECE",
                "R1 (D1 only) macro-F1",
            ],
            rows,
        ),
        "",
        f"95% intervals: {heldout['bootstrap']} bootstrap resamples of the rows. ECE: expected "
        "calibration error of the top-class confidence (10 bins).",
        "",
        "### Selected model per class",
        "",
        "ABCD dev + test (all rows):",
        "",
        _per_class_table(heldout["results"]["R2"]["abcd"]["all"]),
        "",
        "BANKING77 (mapped subset; only five categories have rows):",
        "",
        _per_class_table(heldout["results"]["R2"]["banking77"]["all"]),
        "",
        f"{_unreachable(heldout['results']['R2']['banking77']['all'])} of the BANKING77 rows "
        "were predicted as a category that has no BANKING77 rows (Subscription Issues, "
        "Technical Problems or Product Complaints); they count as errors.",
        "",
        "![ABCD dev + test confusion](figures/confusion_r2_abcd_heldout.png)",
        "![BANKING77 confusion](figures/confusion_r2_banking77.png)",
        "",
    ]
    return lines


def _f(value: float) -> str:
    return f"{value:.3f}"


def _pct(value: float) -> str:
    return f"{value:.1%}"


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def _save(figure: plt.Figure, path: Path) -> None:
    figure.tight_layout()
    figure.savefig(path, dpi=110, metadata={"Software": None})
    plt.close(figure)


def _confusion_figure(matrix: list[list[int]], title: str, path: Path) -> None:
    m = np.asarray(matrix, dtype=float)
    keep_rows = [i for i in range(len(CATEGORIES)) if m[i].sum() > 0]
    norm = m[keep_rows] / m[keep_rows].sum(axis=1, keepdims=True)
    figure, axis = plt.subplots(figsize=(7.2, 0.55 * len(keep_rows) + 1.8))
    axis.imshow(norm, cmap="Blues", vmin=0, vmax=1)
    labels = [SHORT[c] for c in CATEGORIES]
    axis.set_xticks(range(len(CATEGORIES)), labels, rotation=40, ha="right")
    axis.set_yticks(range(len(keep_rows)), [labels[i] for i in keep_rows])
    for r, i in enumerate(keep_rows):
        for j in range(len(CATEGORIES)):
            if m[i, j]:
                colour = "white" if norm[r, j] > 0.6 else "black"
                axis.text(
                    j, r, f"{norm[r, j]:.2f}", ha="center", va="center", fontsize=7, color=colour
                )
    axis.set_xlabel("predicted")
    axis.set_ylabel("true (row-normalised)")
    axis.set_title(title, fontsize=10)
    _save(figure, path)


def heldout_figures(heldout: dict[str, Any], out: Path) -> None:
    results = heldout["results"]["R2"]
    _confusion_figure(
        results["abcd"]["all"]["confusion"],
        "R2: ABCD dev + test",
        out / "confusion_r2_abcd_heldout.png",
    )
    _confusion_figure(
        results["banking77"]["all"]["confusion"],
        "R2: BANKING77 (mapped subset)",
        out / "confusion_r2_banking77.png",
    )


def figures(stats: dict[str, Any], out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    sel = stats["selection"]["selected"]
    cell = stats["cells"][sel]
    _confusion_figure(
        cell["R2"]["oof"]["all"]["confusion"],
        f"{sel} R2: grouped-CV out-of-fold",
        out / "confusion_r2_oof.png",
    )
    _confusion_figure(
        cell["R2"]["d1_heldout"]["confusion"],
        f"{sel} R2: D1 held-out",
        out / "confusion_r2_d1_heldout.png",
    )
    _confusion_figure(
        cell["R1"]["d7_probe"]["confusion"],
        f"{sel} R1 (D1 only): all D7 train rows",
        out / "confusion_r1_d7_probe.png",
    )

    diag = stats["diagnostics"]
    figure, (left, right) = plt.subplots(1, 2, figsize=(9, 3.6))
    for name, label in (("r2_oof", "R2 out-of-fold"), ("d1_heldout", "D1 held-out")):
        cov = diag[name]["coverage"]
        left.plot(
            [c["coverage"] for c in cov], [c["accuracy"] for c in cov], marker="o", label=label
        )
        for c in cov:
            if name == "r2_oof":
                left.annotate(
                    f"{c['threshold']:.1f}",
                    (c["coverage"], c["accuracy"]),
                    fontsize=7,
                    xytext=(3, -9),
                    textcoords="offset points",
                )
        bins = diag[name]["reliability"]["bins"]
        right.plot(
            [b["confidence"] for b in bins],
            [b["accuracy"] for b in bins],
            marker="o",
            label=f"{label} (ECE {diag[name]['reliability']['ece']:.3f})",
        )
    left.set_xlabel("coverage (share auto-labelled)")
    left.set_ylabel("accuracy on that share")
    left.set_title("Coverage vs accuracy by confidence threshold", fontsize=10)
    left.legend(fontsize=8)
    right.plot([0, 1], [0, 1], color="grey", linestyle="--", linewidth=1)
    right.set_xlabel("mean top-class confidence")
    right.set_ylabel("accuracy")
    right.set_title("Reliability", fontsize=10)
    right.legend(fontsize=8)
    _save(figure, out / "confidence.png")
    return [
        "confusion_r2_oof.png",
        "confusion_r2_d1_heldout.png",
        "confusion_r1_d7_probe.png",
        "confidence.png",
    ]


def _params(params: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in params.items()) or "–"


def _per_class_table(evaluation: dict[str, Any]) -> str:
    return _table(
        ["Category", "Precision", "Recall", "F1", "Support"],
        [
            [c, _f(v["precision"]), _f(v["recall"]), _f(v["f1"]), f"{v['support']:,}"]
            for c, v in evaluation["per_class"].items()
            if v["support"] or v["predicted"]
        ],
    )


def _deployment(stats: dict[str, Any]) -> list[str]:
    entry = stats["artifacts"][SHIPPING_REGIME]
    bench = entry.get("bench")
    lines = [
        f"- Artifact `{entry['version']}`: {entry['bytes'] / 2**20:.1f} MB on disk "
        f"(joblib, compress=3), sha256 `{entry['sha256'][:16]}…`."
    ]
    if bench:
        env = stats["environment"]
        lines += [
            f"- Measured on {env['platform']} ({env['machine']}), Python {env['python']}, "
            f"scikit-learn {env['scikit_learn']}; {bench['measures']}.",
            f"- Load: {bench['load_s']:.2f} s. Single ticket: p50 {bench['single_ms_p50']:.2f} ms, "
            f"p95 {bench['single_ms_p95']:.2f} ms, max {bench['single_ms_max']:.2f} ms over "
            f"{bench['calls']:,} calls. Batch of {bench['batch_tickets']}: "
            f"{bench['batch_ms_per_ticket']:.3f} ms per ticket.",
            f"- Peak resident memory of the measuring process: {bench['peak_rss_mb']:.0f} MB "
            f"({bench['peak_rss_mb_before_load']:.0f} MB before loading the model, after "
            "importing Python, NumPy and scikit-learn).",
        ]
    return lines


def render(stats: dict[str, Any], names: list[str], heldout: dict[str, Any] | None = None) -> str:
    sel_info = stats["selection"]
    sel = sel_info["selected"]
    cells, data, tuning = stats["cells"], stats["data"], stats["tuning"]
    rows = data["rows"]
    diag = stats["diagnostics"]
    matrix_rows = []
    for key, config in CONFIGS.items():
        for regime in REGIMES:
            c = cells[key][regime]
            oof = c["oof"]
            held = c["d1_heldout"]
            probe = c.get("d7_probe")
            matrix_rows.append(
                [
                    key + (" **(selected)**" if key == sel and regime == SHIPPING_REGIME else ""),
                    config.name,
                    regime,
                    _f(oof["all"]["macro_f1"]),
                    _f(oof["d1"]["macro_f1"]) if "d1" in oof else _f(oof["all"]["macro_f1"]),
                    _f(oof["d7"]["macro_f1"]) if "d7" in oof else "–",
                    f"{_f(held['macro_f1'])} [{_f(held['macro_f1_ci95'][0])}–"
                    f"{_f(held['macro_f1_ci95'][1])}]",
                    _f(probe["macro_f1"]) + f" / {_f(probe['macro_f1_shared'])}" if probe else "–",
                ]
            )
    grid_rows = [
        [
            key,
            _params(p["params"]),
            _f(p["macro_f1"]),
            "✓" if p["params"] == tuning[key]["params"] else "",
        ]
        for key in CONFIGS
        for p in tuning[key]["points"]
    ]
    edge = [
        f"{key} {g}={tuning[key]['params'][g]}"
        for key in CONFIGS
        for g, values in CONFIGS[key].grid.items()
        if len(values) > 2 and tuning[key]["params"].get(g) in (values[0], values[-1])
    ]
    r2 = cells[sel]["R2"]
    r1 = cells[sel]["R1"]
    beh = diag["behaviour"]
    cov = {c["threshold"]: c for c in diag["r2_oof"]["coverage"]}
    cov_held = {c["threshold"]: c for c in diag["d1_heldout"]["coverage"]}
    lines = [
        "# Classifier evaluation report (P5-T5, PR 1)",
        "",
        "Generated by `python -m resolveai_ml.classifier train`; do not edit by hand. Method: "
        "`ml/src/resolveai_ml/classifier/`; experiment matrix and selection rule frozen in "
        "`configs.py` before the first run. Code at commit "
        f"`{stats['code']['commit']}`{' (uncommitted changes)' if stats['code']['dirty'] else ''};"
        f" seed {stats['protocol']['seed']}; train.jsonl sha256 "
        f"`{data['train_jsonl_sha256'][:12]}…` (`prepare` v{data['preprocess_version']}).",
        "",
        "> **Read the numbers with these limits.** D1 (Bitext) is synthetic and templated: its "
        "held-out texts stay close to training texts even with grouping (median best similarity "
        "0.84, preprocessing report §3), so D1 scores are **optimistic**. D7 (ABCD) is "
        "**human-written role-play** for a fictional store, not real customer tickets. Technical "
        "Problems and Product Complaints come from D7 only "
        f"({rows['R2_train_d7']:,} D7 rows in all). There is **no hand-labelled gold set** "
        "(labelling deferred): the held-out evaluation in §6 uses ABCD dev + test (dataset "
        "scenario labels) and a BANKING77 subset (human intent labels, another domain).",
        "",
        "## 1. Data and boundaries",
        "",
        _table(
            ["Set", "Rows", "Used for"],
            [
                ["R1 train (D1 train)", f"{rows['R1_train']:,}", "R1 CV and final fit"],
                [
                    "R2 train (D1 train + D7 train)",
                    f"{rows['R2_train']:,}",
                    "tuning, selection, R2 CV and final fit",
                ],
                [
                    "D1 held-out",
                    f"{rows['d1_heldout']:,}",
                    "sealed; evaluated once, after selection",
                ],
                [
                    "D7 train (probe for R1)",
                    f"{rows['d7_probe']:,}",
                    "R1 models only: they never trained on D7",
                ],
                [
                    "ABCD dev + test",
                    f"{heldout['data']['abcd']['rows']:,}" if heldout else "–",
                    "held-out evaluation only (§6), after selection",
                ],
                [
                    "BANKING77 mapped subset",
                    f"{heldout['data']['banking77']['scored']:,}" if heldout else "–",
                    "held-out evaluation only (§6), after selection",
                ],
            ],
        ),
        "",
        f"- Cross-validation: {stats['protocol']['folds']}-fold StratifiedGroupKFold, stratified "
        "on source and category, grouped by the P5-T4 near-duplicate groups "
        f"({data['groups_r2']:,} groups in R2); no group is on both sides of a fold "
        "(asserted). Every vectoriser is fitted inside the fold.",
        "- Checked before training: train.jsonl matches the preprocessing report's sha256; "
        "labels follow the approved training map; all D7 rows are ABCD train rows (so no ABCD "
        "dev or test conversation); no D1 held-out row is in any training set; preprocessing "
        "never reads BANKING77.",
        '- Class imbalance: `class_weight="balanced"` (ComplementNB: the same weights as '
        "sample weights); no resampling.",
        "- Macro-F1 averages over the categories present in the evaluated rows' true labels. "
        "A category a model cannot predict but the rows contain counts as F1 = 0 (R1 on D7 "
        "rows). *Shared* macro-F1 averages over the six categories D1 also covers.",
        "",
        "## 2. Results: experiment matrix",
        "",
        "Macro-F1. CV = grouped out-of-fold on the regime's training rows; D1 held-out with a "
        "bootstrap 95% interval (1,000 resamples); probe = R1 model on all D7 train rows, 8-class "
        "/ shared 6-class macro-F1. R1 reuses R2's tuned parameters.",
        "",
        _table(
            [
                "Config",
                "Model",
                "Regime",
                "CV all",
                "CV D1 rows",
                "CV D7 rows",
                "D1 held-out [95% CI]",
                "D7 probe (8 / 6)",
            ],
            matrix_rows,
        ),
        "",
        "## 3. Model selection (frozen rule)",
        "",
        f"Rule: the best LR (C2/C3) is kept unless C4 (LinearSVC) beats it on R2 CV macro-F1 by "
        f"more than {sel_info['margin'] * 100:.1f} point. Best LR: **{sel_info['best_lr']}** "
        f"({_f(sel_info['best_lr_macro_f1'])}); C4: {_f(sel_info['svm_macro_f1'])}; "
        f"difference C4 − LR = {sel_info['svm_minus_lr'] * 100:+.2f} points. "
        f"**Selected: {sel} ({CONFIGS[sel].name}) trained on R2**"
        + (
            ", wrapped in group-aware sigmoid calibration."
            if sel_info["calibrated"]
            else " (native probabilities; no calibration wrapper)."
        )
        + f" Decided at {sel_info['decided_at']}, before the R1 runs, the final fits and the D1 "
        "held-out evaluation.",
        "",
        "### Tuning grid (R2 grouped-CV out-of-fold macro-F1)",
        "",
        _table(["Config", "Parameters", "CV macro-F1", "Chosen"], grid_rows),
        "",
        (
            f"- Chosen values at the end of their grid: {', '.join(edge)}. The grid "
            "was frozen and was not extended; a wider search might score a little higher."
            if edge
            else "- No chosen value is on the edge of its grid."
        ),
        "- Convergence warnings during CV: "
        + ", ".join(f"{k} {tuning[k]['not_converged']}" for k in ELIGIBLE)
        + ".",
        "- The CV scores used for selection are the same scores reported above, so the selected "
        "config's CV figure carries a small selection optimism (a small grid; no nested CV).",
        "",
        f"## 4. Selected model in detail ({sel})",
        "",
        "### R2, grouped-CV out-of-fold (all rows)",
        "",
        _per_class_table(r2["oof"]["all"]),
        "",
        f"Accuracy {_f(r2['oof']['all']['accuracy'])}; weighted F1 "
        f"{_f(r2['oof']['all']['weighted_f1'])}. On D7 rows only: macro-F1 "
        f"{_f(r2['oof']['d7']['macro_f1'])}, accuracy {_f(r2['oof']['d7']['accuracy'])}; this is "
        "the CV estimate for Technical Problems and Product Complaints (held-out: §6).",
        "",
        "### R2, D1 held-out",
        "",
        _per_class_table(r2["d1_heldout"]),
        "",
        f"Accuracy {_f(r2['d1_heldout']['accuracy'])}. "
        + (
            "Predictions into D7-only categories on D1 rows: "
            + ", ".join(
                f"{c} {r2['d1_heldout']['per_class'][c]['predicted']}"
                for c in ("technical_problems", "product_complaints")
            )
            + "."
        ),
        "",
        "### R1 (D1 only) on D7 train rows: domain-shift probe",
        "",
        _per_class_table(r1["d7_probe"]),
        "",
        f"Macro-F1 {_f(r1['d7_probe']['macro_f1'])} over 8 categories "
        f"({_f(r1['d7_probe']['macro_f1_shared'])} over the shared six), against "
        f"{_f(r1['d1_heldout']['macro_f1'])} on D1 held-out: the gap shows how far D1-only "
        "scores overstate performance on differently written tickets.",
        "",
        "### Figures",
        "",
        *[f"![{n}](figures/{n})" for n in names],
        "",
        "### Confidence: coverage and calibration",
        "",
        _table(
            [
                "Threshold",
                "Coverage (R2 CV)",
                "Accuracy (R2 CV)",
                "Coverage (D1 held-out)",
                "Accuracy (D1 held-out)",
            ],
            [
                [
                    t,
                    _pct(cov[t]["coverage"]),
                    _pct(cov[t]["accuracy"]),
                    _pct(cov_held[t]["coverage"]),
                    _pct(cov_held[t]["accuracy"]),
                ]
                for t in cov
            ],
        ),
        "",
        f"Expected calibration error (10 bins): R2 CV {_f(diag['r2_oof']['reliability']['ece'])},"
        f" D1 held-out {_f(diag['d1_heldout']['reliability']['ece'])}. This is evidence for "
        "P5-T8's needs-review threshold (currently 0.60); P5-T5 does not change it.",
        "",
        "### Top features per category (largest weights)",
        "",
        _table(
            ["Category", "Features (`word__` word n-gram, `char__` character n-gram)"],
            [[c, ", ".join(f"`{f}`" for f in feats)] for c, feats in diag["top_features"].items()],
        ),
        "",
        "### Behavioural checks (handwritten sentences, `ml/tests/fixtures/`)",
        "",
        _table(
            ["Regime", "Cases", "Top-1", "Top-2", "Cases in a category the model knows"],
            [
                [r, b["cases"], b["top1"], b["top2"], b["cases_with_supported_category"]]
                for r, b in beh.items()
            ],
        ),
        "",
        "Misses (R2): "
        + (
            ", ".join(
                f"expected {x['expected']} → {x['top1']}"
                for x in beh[SHIPPING_REGIME]["results"]
                if x["top1"] != x["expected"]
            )
            or "none"
        )
        + ". No pass mark was set in advance; the local regression test pins these counts.",
        "",
        "## 5. Deployment measurements",
        "",
        *_deployment(stats),
        f"- Refitting the selected model gives identical probabilities on D1 held-out: "
        f"{diag['refit_identical_probabilities']}.",
        "- Run time on this machine: "
        + ", ".join(
            f"{k.removesuffix('_s').replace('_', ' ')} {v:.0f} s"
            for k, v in stats["timing"].items()
        )
        + ".",
        "",
        *_heldout_section(heldout),
        "## 7. Limitations",
        "",
        "- D1 scores are optimistic (templated, synthetic text). D7 is role-play. Neither is "
        "real customer traffic, and no evaluation here uses real tickets or human labels read "
        "from the text by us.",
        "- ABCD dev + test shares D7's source and the training map; BANKING77 is another domain "
        "and covers five categories. No set measures Subscription Issues, Technical Problems or "
        "Product Complaints outside ABCD.",
        "- Technical Problems and Product Complaints rest on D7 alone, a few hundred training "
        "rows each, from a single store scenario (site errors; stain, colour and size returns).",
        "- R1 reuses R2's parameters (approved), so its scores are not separately tuned.",
        "- The probe uses ABCD's train split; its rows are D7 text the R1 model never saw.",
        "",
        "## Attribution",
        "",
        ATTRIBUTION,
        "",
    ]
    return "\n".join(lines)


def render_card(stats: dict[str, Any], heldout: dict[str, Any] | None = None) -> str:
    sel_info = stats["selection"]
    sel = sel_info["selected"]
    r2 = stats["cells"][sel]["R2"]
    r1 = stats["cells"][sel]["R1"]
    entry = stats["artifacts"][SHIPPING_REGIME]
    held = r2["d1_heldout"]
    beh = stats["diagnostics"]["behaviour"][SHIPPING_REGIME]
    weakest = min(r2["oof"]["all"]["per_class"].items(), key=lambda kv: kv[1]["f1"])
    lines = [
        f"# Model card: {entry['version']}",
        "",
        "Generated from `stats.json` by `python -m resolveai_ml.classifier train` (P5-T5); see "
        "[EVAL_REPORT.md](EVAL_REPORT.md) for every figure.",
        "",
        "## Model",
        "",
        f"- {CONFIGS[sel].name} ({sel}), parameters {_params(stats['tuning'][sel]['params'])}, "
        '`class_weight="balanced"`'
        + (", sigmoid-calibrated with group-aware folds." if sel_info["calibrated"] else "."),
        "- Input: ticket text passed through `prepare()` version "
        f"{stats['data']['preprocess_version']} (`resolveai_ml.preprocess.text`). Output: one of "
        "8 categories with a probability for each.",
        f"- Artifact: `ml/artifacts/{entry['version']}/model.joblib` (git-ignored), "
        f"{entry['bytes'] / 2**20:.1f} MB, sha256 `{entry['sha256']}`; `metadata.json` beside it "
        "records parameters, data hash, versions and metrics. Load only after checking the hash "
        "(joblib files execute code when loaded).",
        f"- Selected by a rule frozen before the experiments (R2 grouped-CV macro-F1; LR kept "
        f"within {sel_info['margin'] * 100:.1f} point of LinearSVC), before any held-out "
        "evaluation.",
        "",
        "## Intended use",
        "",
        "Suggesting a category for an incoming support ticket in ResolveAI, with a human agent "
        "reviewing low-confidence suggestions and able to override any of them. Not for "
        "decisions without human review, other domains or languages, or messages that are not "
        "support requests. English only.",
        "",
        "## Training data",
        "",
        f"- D1 Bitext train split ({stats['data']['rows']['R1_train']:,} rows; synthetic, "
        "templated) and D7 ABCD train split "
        f"({stats['data']['rows']['R2_train_d7']:,} rows; human-written role-play), mapped by "
        "the approved training map ([LABEL_MAPPING.md](../../data/LABEL_MAPPING.md)).",
        "- Technical Problems and Product Complaints come only from D7.",
        "- Excluded: the D1 held-out split, ABCD dev/test (held-out evaluation) and any "
        "training row near-duplicating one of 600 ABCD dev/test sample tickets (P5-T4); "
        "BANKING77 is evaluation only.",
        "",
        "## Evaluation",
        "",
        _table(
            ["Set", "Macro-F1", "Accuracy", "Note"],
            [
                [
                    "R2 grouped-CV out-of-fold",
                    _f(r2["oof"]["all"]["macro_f1"]),
                    _f(r2["oof"]["all"]["accuracy"]),
                    "selection set; slightly optimistic",
                ],
                [
                    "… D7 rows only",
                    _f(r2["oof"]["d7"]["macro_f1"]),
                    _f(r2["oof"]["d7"]["accuracy"]),
                    "CV estimate for all 8 categories",
                ],
                [
                    "D1 held-out",
                    f"{_f(held['macro_f1'])} [{_f(held['macro_f1_ci95'][0])}–"
                    f"{_f(held['macro_f1_ci95'][1])}]",
                    _f(held["accuracy"]),
                    "optimistic: templated text",
                ],
                *_card_heldout_rows(heldout),
            ],
        ),
        "",
        f"- D1-only counterpart on D7 rows: macro-F1 {_f(r1['d7_probe']['macro_f1'])} "
        "(it cannot predict two categories), showing the cost of the D1 domain alone.",
        f"- Weakest category in CV: {weakest[0]} (F1 {_f(weakest[1]['f1'])}).",
        f"- Handwritten behavioural sentences: top-1 {beh['top1']}/{beh['cases']}, top-2 "
        f"{beh['top2']}/{beh['cases']}, well below the CV accuracy: phrasing unlike the "
        "training sources is the main risk.",
        "",
        "## Limitations and risks",
        "",
        "- No real customer tickets in training or evaluation, and no human-labelled gold set "
        "(labelling deferred): there is no hand-labelled accuracy or agreement figure. Real "
        "tickets will differ in length, spelling, topics and mixtures of requests.",
        "- Category boundaries follow ResolveAI's labelling guide; organisations that rename or "
        "add categories need retraining.",
        "- Confidence is better calibrated on the training sources than it will be on new text; "
        "monitor override rates and the share below the review threshold (AI_ML_STRATEGY §4).",
        "",
        "## Reproduce",
        "",
        "`cd ml && uv run python -m resolveai_ml.data.acquire D1 D7 D6 && uv run python -m "
        "resolveai_ml.preprocess && uv run python -m resolveai_ml.classifier train && uv run "
        "python -m resolveai_ml.classifier evaluate` "
        f"(seed {stats['protocol']['seed']}; scikit-learn "
        f"{stats['environment']['scikit_learn']}).",
        "",
        "## Attribution",
        "",
        ATTRIBUTION,
        "",
    ]
    return "\n".join(lines)


def _card_heldout_rows(heldout: dict[str, Any] | None) -> list[list[str]]:
    if heldout is None:
        return [["ABCD dev + test, BANKING77", "pending", "pending", "run `classifier evaluate`"]]
    out = []
    notes = {
        "abcd": "headline held-out: dataset scenario labels, same source as training",
        "banking77": "independent human labels; banking, 5 categories",
    }
    for name in ("abcd", "banking77"):
        r = heldout["results"]["R2"][name]["all"]
        out.append(
            [
                SET_NAMES[name],
                f"{_f(r['macro_f1'])} [{_f(r['macro_f1_ci95'][0])}–{_f(r['macro_f1_ci95'][1])}]",
                _f(r["accuracy"]),
                notes[name],
            ]
        )
    return out


def write(stats: dict[str, Any], out: Path, heldout: dict[str, Any] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    heldout = current_heldout(stats, heldout)
    names = figures(stats, out / "figures")
    if heldout:
        heldout_figures(heldout, out / "figures")
    (out / "stats.json").write_text(
        json.dumps(stats, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "EVAL_REPORT.md").write_text(render(stats, names, heldout), encoding="utf-8")
    (out / "MODEL_CARD.md").write_text(render_card(stats, heldout), encoding="utf-8")
