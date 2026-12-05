"""``prepare``: the model-input text function, an exact copy of ml/…/preprocess/text.py.

ml_runtime never imports the offline ``ml/`` package (AI_ML_STRATEGY rule 5), so it carries its
own copy. Both copies must pass ml/tests/fixtures/preprocess_golden.json
(tests/test_ml_runtime.py checks this one), and every model artifact records the
``PREPROCESS_VERSION`` it was trained with; the loader refuses an artifact whose version differs.

Steps: Unicode NFKC; every entity (URL, email, phone number, number of 6+ digits, ``{{…}}``
placeholder, scrubbing token such as ``<PII>``) becomes the one neutral token ``__ent__``;
repeated tokens collapse to one; casefold; whitespace collapsed.
"""

import re
import unicodedata

PREPROCESS_VERSION = "1"
ENTITY = "__ent__"

_PATTERNS = (
    re.compile(r"\{\{[^{}]*\}\}"),  # D1 placeholders: {{Order Number}}
    re.compile(r"<(?:PII|EMAIL|PHONE|NUMBER|USER|URL)>", re.IGNORECASE),  # scrubbing tokens
    re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE),  # URLs (before emails and numbers)
    re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),  # emails
    re.compile(r"\+\d[\d\s().-]{7,}\d"),  # international phone numbers
    re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b"),  # 10-digit phone numbers
    re.compile(r"\b\d{6,}\b"),  # long numbers: order, account and card fragments
)
_REPEATED = re.compile(rf"{ENTITY}(?:\W*{ENTITY})+")
_WORD = re.compile(r"\w+")


def prepare(text: str) -> str:
    """Model input for one ticket text."""
    text = unicodedata.normalize("NFKC", text)
    for pattern in _PATTERNS:
        text = pattern.sub(f" {ENTITY} ", text)
    text = _REPEATED.sub(ENTITY, text)
    return " ".join(text.casefold().split())


def has_words(prepared: str) -> bool:
    """False when nothing but entity tokens and punctuation is left."""
    return any(word != ENTITY for word in _WORD.findall(prepared))
