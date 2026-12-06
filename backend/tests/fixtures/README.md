# Test fixtures

## ml_runtime_parity.json

Written by `python -m resolveai_ml.runtime_fixture` (in `ml/`) from the shipped model artifacts.
For each row it holds the input text, the dataset's own label, and the probabilities the offline
pipeline gives; `tests/test_ml_runtime.py` checks that `ml_runtime` reproduces them and that
macro-F1 on these rows stays at or above the recorded floor (measured value minus 0.02). The
floors guard against regressions on these exact rows; they are not evaluation results (see
[docs/MODEL_EVALUATION.md](../../../docs/MODEL_EVALUATION.md)).

It contains text from two openly licensed datasets, redistributed under their licences:

- **BANKING77**: 200 rows of the test split, text unchanged; labels are the authors' intents
  mapped to ResolveAI categories by `BANKING77_EVAL` (ml/src/resolveai_ml/labels.py). © PolyAI,
  Casanueva et al. 2020, "Efficient Intent Detection with Dual Sentence Encoders"
  (https://arxiv.org/abs/2003.04807). Licence: Creative Commons Attribution 4.0 International,
  https://creativecommons.org/licenses/by/4.0/. Changes: rows sampled; labels mapped.
- **GoEmotions**: 200 rows of the test split; the authors' `[NAME]` mask is written as `<PII>`;
  labels are the authors' sentiment grouping of their emotion annotations. © Google Research,
  Demszky et al. 2020, "GoEmotions: A Dataset of Fine-Grained Emotions", ACL 2020. Licensed under
  the Apache License, Version 2.0 (https://www.apache.org/licenses/LICENSE-2.0); distributed on an
  "AS IS" basis, without warranties or conditions of any kind. Changes: rows sampled; mask
  renamed; labels grouped.

The full licence and attribution record is [ml/data/LICENSES.md](../../../ml/data/LICENSES.md).

## embedder_parity.json

Written by `python -m resolveai_ml.embedder.fixture` (in `ml/`, `--group embedder`). Twelve short
texts written for this fixture (no dataset text) with the 384-dimensional vectors the original
PyTorch weights of `sentence-transformers/all-MiniLM-L6-v2` give at the pinned revision (mean
pooling, L2 norm), after the script has checked the lock's ONNX file agrees to 1e-5.
`tests/test_ml_runtime_embed.py` checks that `ml_runtime.embed` reproduces them, and keeps three
similarity orderings the reference model gives (a regression guard, not an evaluation). The model
is Apache-2.0 and is not redistributed here: only its outputs on these texts are stored.
