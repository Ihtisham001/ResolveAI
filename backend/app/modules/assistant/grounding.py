"""Grounded prompt and the post-validation of drafts (P7-T4, AI_ML_STRATEGY §3.5). Pure code.

* ``build_prompt``: the versioned prompt (``ml_runtime/prompts/reply-v1.md``) with numbered
  sources ([1] … [n]: heading path + passage) and the customer's message.
* ``validate``: a cheap hallucination guard, not a proof of faithfulness. It flags citations of
  sources that were not given, and sentences with policy-like content (numbers, money, durations,
  percentages) that cite nothing. ``INSUFFICIENT`` from the model means it declined.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

PROMPT_VERSION = "reply-v1"
PROMPT = Path(__file__).resolve().parents[3] / "ml_runtime" / "prompts" / f"{PROMPT_VERSION}.md"
INSUFFICIENT = "INSUFFICIENT"
COMPANY = "the company"

_CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_POLICY = re.compile(
    r"\d|[£$€%]|\b(?:days?|hours?|weeks?|months?|years?|minutes?|working days?|free of charge)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Source:
    number: int
    title: str
    heading_path: str
    content: str


def build_prompt(template: str, sources: list[Source], ticket_text: str) -> str:
    blocks = "\n\n".join(
        f"[{s.number}] {s.title}" + (f" > {s.heading_path}" if s.heading_path else "")
        + f"\n{s.content}"
        for s in sources
    )  # fmt: skip
    return (
        template.replace("{company}", COMPANY)
        .replace("{sources}", blocks)
        .replace("{ticket}", ticket_text.strip())
    )


def load_template(path: Path = PROMPT) -> str:
    return path.read_text(encoding="utf-8")


@dataclass
class Validation:
    declined: bool = False
    cited: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)
    uncited_claims: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.declined and not self.invalid_citations and not self.uncited_claims


def citations(text: str) -> list[int]:
    return [int(n) for match in _CITATION.findall(text) for n in match.split(",")]


def validate(draft: str, source_count: int) -> Validation:
    stripped = draft.strip().strip(".").strip()
    if stripped.upper().startswith(INSUFFICIENT):
        return Validation(declined=True)
    found = citations(draft)
    result = Validation(
        cited=sorted({n for n in found if 1 <= n <= source_count}),
        invalid_citations=sorted({n for n in found if not 1 <= n <= source_count}),
    )
    for sentence in (s.strip() for s in _SENTENCE.split(draft)):
        if not sentence:
            continue
        without = _CITATION.sub("", sentence)
        if _POLICY.search(without) and not _CITATION.search(sentence):
            result.uncited_claims.append(sentence)
    return result
