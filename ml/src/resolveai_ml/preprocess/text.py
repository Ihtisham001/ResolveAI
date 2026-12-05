"""``prepare``: the one text function used for training and, from P5-T7, for inference.

Standard library only and self-contained, so the online runtime can carry an identical copy;
both must pass ml/tests/fixtures/preprocess_golden.json. Bump ``PREPROCESS_VERSION`` whenever
the output for any input changes (the golden file must then be regenerated and reviewed).

Steps: Unicode NFKC; every entity (URL, email, phone number, number of 6+ digits, D1 ``{{…}}``
placeholder, D7 scrubbing token such as ``<PII>``) becomes the one neutral token ``__ent__``, so
neither the label nor the source dataset can be read from it; repeated tokens collapse to one;
casefold; whitespace collapsed. Amounts, short numbers and punctuation are kept.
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
