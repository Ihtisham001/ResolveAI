"""Split a Markdown article into search chunks (P7-T2, AI_ML_STRATEGY §3.5). Pure functions.

* **Heading-aware.** ``#``, ``##`` and ``###`` headings open sections; every chunk keeps the path
  of headings it sits under ("Returns > Damaged items"), and the article title leads the text that
  is embedded, so a short piece still says what it is about.
* **Sized for the embedder.** The shipped MiniLM reads at most 256 tokens (longer text is cut), so
  a chunk holds at most ``MAX_TOKENS`` of the embedder's own tokens (the strategy's ~400 assumed a
  longer-input model), with ``OVERLAP_TOKENS`` of the previous piece repeated when a section has
  to be split. Paragraphs are kept whole when they fit; longer ones split at sentences, then words.
* Fenced code blocks are kept as they are; headings inside them are not headings.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

MAX_TOKENS = 200
OVERLAP_TOKENS = 40
_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")

Counter = Callable[[str], int]


def approximate_tokens(text: str) -> int:
    """Without a tokenizer: about 1.3 word pieces per word (tests, previews)."""
    return max(1, round(len(text.split()) * 1.3))


@dataclass(frozen=True)
class Chunk:
    index: int
    heading_path: str
    content: str
    token_count: int

    def embedding_text(self, title: str) -> str:
        path = f"{title} > {self.heading_path}" if self.heading_path else title
        return f"{path}\n{self.content}"


def sections(markdown: str) -> Iterator[tuple[str, list[str]]]:
    """(heading path, paragraphs) for each section with text, in order."""
    path: list[tuple[int, str]] = []
    paragraphs: list[str] = []
    current: list[str] = []
    fenced = False

    def close_paragraph() -> None:
        if current:
            paragraphs.append("\n".join(current).strip())
            current.clear()

    def heading_path() -> str:
        return " > ".join(text for _, text in path)

    for line in markdown.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            current.append(line)
            continue
        heading = None if fenced else _HEADING.match(line)
        if heading:
            close_paragraph()
            if paragraphs:
                yield heading_path(), [p for p in paragraphs if p]
                paragraphs = []
            level = len(heading.group(1))
            path = [(lvl, text) for lvl, text in path if lvl < level]
            path.append((level, heading.group(2).strip()))
        elif not line.strip() and not fenced:
            close_paragraph()
        else:
            current.append(line)
    close_paragraph()
    if paragraphs:
        yield heading_path(), [p for p in paragraphs if p]


def _pieces(paragraph: str, count: Counter, limit: int) -> list[str]:
    """The paragraph, or its sentences (or words) grouped to fit ``limit`` tokens."""
    if count(paragraph) <= limit:
        return [paragraph]
    units = _SENTENCE.split(paragraph)
    if len(units) == 1:
        units = paragraph.split()
    out: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current} {unit}".strip()
        if current and count(candidate) > limit:
            out.append(current)
            current = unit
        else:
            current = candidate
        while count(current) > limit and " " in current:  # one unit longer than the limit
            words = current.split()
            half = max(1, len(words) // 2)
            out.append(" ".join(words[:half]))
            current = " ".join(words[half:])
    if current:
        out.append(current)
    return out


def _tail(text: str, count: Counter, tokens: int) -> str:
    """The last words of ``text`` that fit in ``tokens``."""
    words = text.split()
    taken: list[str] = []
    for word in reversed(words):
        if count(" ".join([word, *taken])) > tokens:
            break
        taken.insert(0, word)
    return " ".join(taken)


def chunk_markdown(
    markdown: str,
    count: Counter = approximate_tokens,
    max_tokens: int = MAX_TOKENS,
    overlap_tokens: int = OVERLAP_TOKENS,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading_path, paragraphs in sections(markdown):
        pieces = [p for paragraph in paragraphs for p in _pieces(paragraph, count, max_tokens)]
        current = ""
        for piece in pieces:
            candidate = f"{current}\n\n{piece}".strip()
            if current and count(candidate) > max_tokens:
                chunks.append(Chunk(len(chunks), heading_path, current, count(current)))
                overlap = _tail(current, count, overlap_tokens)
                joined = f"{overlap} {piece}".strip()
                current = joined if count(joined) <= max_tokens else piece
            else:
                current = candidate
        if current:
            chunks.append(Chunk(len(chunks), heading_path, current, count(current)))
    return chunks
