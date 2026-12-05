"""Text helpers for the EDA (P5-T2): normalisation, placeholders, and ABCD tickets."""

import re
import unicodedata
from typing import Any

PLACEHOLDER = re.compile(r"\{\{[^{}]+\}\}")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_LONG_NUMBER = re.compile(r"\b\d{6,}\b")
_WORD = re.compile(r"[a-z0-9']+")

# How a conversation becomes a ticket: the customer's turns before the agent's first action
# (looking up the account), at most this many, without turns that only give identity details.
MAX_TICKET_TURNS = 3


def normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def words(text: str) -> list[str]:
    return _WORD.findall(normalise(text))


def strip_placeholders(text: str) -> str:
    return normalise(PLACEHOLDER.sub(" ", text))


def _identity_values(scenario: dict[str, Any]) -> list[str]:
    personal = scenario.get("personal") or {}
    order = scenario.get("order") or {}
    values = [str(personal.get(k) or "") for k in ("customer_name", "email", "phone", "username")]
    values += [str(order.get(k) or "") for k in ("order_id", "account_id")]
    name = str(personal.get("customer_name") or "")
    values += name.split()  # first and last name on their own
    return sorted({v for v in values if len(v) >= 3}, key=len, reverse=True)


def scrub(text: str, scenario: dict[str, Any]) -> str:
    """Replace the (fictional) customer's identity details and generic PII with tokens."""
    for value in _identity_values(scenario):
        text = re.sub(re.escape(value), "<PII>", text, flags=re.IGNORECASE)
    text = _EMAIL.sub("<EMAIL>", text)
    text = _PHONE.sub("<PHONE>", text)
    return _LONG_NUMBER.sub("<NUMBER>", text)


# Words that carry no request: greetings, self-introductions and identity field names.
# fmt: off
_NO_CONTENT = frozenset([
    "hi", "hello", "hey", "hiya", "there", "yo", "ho", "good", "morning", "afternoon", "evening",
    "greetings", "howdy", "thanks", "thank", "you", "yes", "yeah", "yep", "sure", "ok", "okay",
    "i", "im", "i'm", "am", "this", "is", "it", "its", "it's", "my", "me", "the", "and", "a",
    "here", "name", "name's", "names", "username", "email", "phone", "order", "id", "account",
    "number",
])
# fmt: on


def has_content(text: str) -> bool:
    """False for turns or tickets that only greet, introduce or identify the customer."""
    rest = re.sub(r"<[A-Z]+>", " ", text, flags=re.IGNORECASE)
    return any(w not in _NO_CONTENT for w in words(rest))


def abcd_ticket(conversation: dict[str, Any], max_turns: int = MAX_TICKET_TURNS) -> str:
    turns: list[str] = []
    for speaker, text in conversation["original"]:
        if speaker == "action" or len(turns) == max_turns:
            break
        if speaker != "customer":
            continue
        cleaned = scrub(text, conversation["scenario"]).strip()
        if has_content(cleaned):
            turns.append(cleaned)
    return " ".join(turns)
