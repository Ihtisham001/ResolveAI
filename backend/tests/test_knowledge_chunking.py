"""Chunking (P7-T2): headings, sizes, overlap, code fences. No model needed."""

from app.modules.knowledge.chunking import (
    MAX_TOKENS,
    Chunk,
    approximate_tokens,
    chunk_markdown,
    sections,
)

ARTICLE = """Intro line before any heading.

# Returns

You can return items within 30 days.

## Damaged items

Send a photo of the damage. We replace it for free.

```
## not a heading inside code
```

### Fragile goods

Glass is packed twice.

## Refund timing

Refunds reach your card in 5 to 10 working days.
"""


def test_sections_follow_the_heading_path() -> None:
    found = [(path, len(paragraphs)) for path, paragraphs in sections(ARTICLE)]
    assert found == [
        ("", 1),
        ("Returns", 1),
        ("Returns > Damaged items", 2),
        ("Returns > Damaged items > Fragile goods", 1),
        ("Returns > Refund timing", 1),
    ]


def test_code_fences_keep_their_lines_and_hide_headings() -> None:
    chunks = chunk_markdown(ARTICLE)
    damaged = next(c for c in chunks if c.heading_path == "Returns > Damaged items")
    assert "## not a heading inside code" in damaged.content
    assert not any(c.heading_path.endswith("not a heading inside code") for c in chunks)


def test_small_sections_are_one_chunk_each_with_consecutive_indexes() -> None:
    chunks = chunk_markdown(ARTICLE)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert len(chunks) == 5
    assert all(c.token_count == approximate_tokens(c.content) for c in chunks)


def test_long_sections_split_under_the_limit_with_overlap() -> None:
    sentence = "Our warehouse ships orders every weekday before noon from the central depot."
    body = "## Shipping\n\n" + " ".join([sentence] * 60)
    chunks = chunk_markdown(body)
    assert len(chunks) > 1
    assert all(c.token_count <= MAX_TOKENS for c in chunks)
    assert all(c.heading_path == "Shipping" for c in chunks)
    # The next chunk repeats the end of the previous one.
    tail = chunks[0].content.split()[-3:]
    assert chunks[1].content.split()[:10].count(tail[0]) >= 1


def test_a_single_huge_word_run_still_splits() -> None:
    chunks = chunk_markdown("word " * 1000, max_tokens=50, overlap_tokens=5)
    assert len(chunks) > 10 and all(c.token_count <= 50 for c in chunks)


def test_embedding_text_leads_with_title_and_path() -> None:
    chunk = Chunk(0, "Returns > Damaged items", "Send a photo.", 4)
    assert chunk.embedding_text("Returns policy") == (
        "Returns policy > Returns > Damaged items\nSend a photo."
    )
    assert Chunk(0, "", "Hi", 1).embedding_text("FAQ") == "FAQ\nHi"


def test_empty_article_has_no_chunks() -> None:
    assert chunk_markdown("") == []
    assert chunk_markdown("# Only a heading\n") == []
