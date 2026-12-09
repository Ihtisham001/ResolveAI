"""Reply assistant pieces (P7-T4) that need no database: prompt, validator, gate, LLM clients."""

import uuid

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.assistant import grounding, llm
from app.modules.assistant.schemas import SuggestionDecision
from app.modules.assistant.service import is_sufficient, select_sources
from app.modules.knowledge.search import Hit


def test_prompt_numbers_the_sources_and_keeps_the_rules() -> None:
    template = grounding.load_template()
    assert "INSUFFICIENT" in template and "{sources}" in template and "{ticket}" in template
    prompt = grounding.build_prompt(
        template,
        [grounding.Source(1, "Refunds", "Timing", "Refunds take 5 to 10 days."),
         grounding.Source(2, "Returns", "", "30 days to return.")],
        "  Where is my refund?  ",
    )  # fmt: skip
    assert "[1] Refunds > Timing\nRefunds take 5 to 10 days." in prompt
    assert "[2] Returns\n30 days to return." in prompt
    assert prompt.rstrip().endswith("Where is my refund?")
    assert "{" not in prompt


def test_validation_accepts_cited_claims() -> None:
    result = grounding.validate("Thanks for asking! Refunds take 5 to 10 days [1]. Sorry [2].", 2)
    assert result.ok and result.cited == [1, 2]


def test_validation_flags_invalid_citations_and_uncited_policy_claims() -> None:
    result = grounding.validate("You have 30 days to return it. We will help [3]. Hi.", 2)
    assert result.invalid_citations == [3]
    assert result.uncited_claims == ["You have 30 days to return it."]
    assert not result.ok
    assert grounding.validate("It costs £3.95 [1, 2].", 2).ok
    assert not grounding.validate("Delivery is free of charge.", 1).ok


def test_the_models_insufficient_is_a_decline() -> None:
    assert grounding.validate("INSUFFICIENT", 3).declined
    assert grounding.validate(" insufficient. ", 3).declined
    assert not grounding.validate("Sufficient detail [1].", 3).declined


def _hit(article: uuid.UUID, similarity: float | None) -> Hit:
    return Hit(uuid.uuid4(), article, similarity=similarity)


def test_sources_take_at_most_two_per_article_and_five_in_all() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    hits = [_hit(a, 0.9), _hit(a, 0.8), _hit(a, 0.7), _hit(b, 0.6), _hit(b, 0.5), _hit(c, 0.4),
            _hit(c, 0.3)]  # fmt: skip
    chosen = select_sources(hits)
    assert len(chosen) == 5
    assert [h.article_id for h in chosen].count(a) == 2


def test_sufficiency_needs_a_close_enough_passage() -> None:
    a = uuid.uuid4()
    assert is_sufficient([_hit(a, 0.5)], 0.427)
    assert not is_sufficient([_hit(a, 0.3)], 0.427)
    assert not is_sufficient([_hit(a, None)], 0.427)  # keyword-only match: no similarity
    assert not is_sufficient([], 0.427)


@pytest.mark.anyio
async def test_no_llm_and_an_unreachable_one_are_unavailable() -> None:
    with pytest.raises(llm.LlmUnavailableError):
        await llm.NoLlm().generate("hi")
    with pytest.raises(llm.LlmUnavailableError):
        await llm.Ollama("http://127.0.0.1:9", "m", 2).generate("hi")
    with pytest.raises(llm.LlmUnavailableError):
        await llm.Ollama("file:///etc/passwd", "m", 2).generate("hi")


def test_provider_from_settings() -> None:
    assert isinstance(llm.from_settings(Settings()), llm.NoLlm)
    ollama = llm.from_settings(Settings(llm_provider="ollama", llm_model="qwen2.5:7b"))
    assert isinstance(ollama, llm.Ollama) and ollama.model == "qwen2.5:7b"
    compatible = llm.from_settings(Settings(llm_provider="openai_compatible", llm_api_key="k"))
    assert isinstance(compatible, llm.OpenAICompatible) and compatible.api_key == "k"


def test_decision_body() -> None:
    assert SuggestionDecision(status="discarded").message_id is None
    SuggestionDecision(status="used", message_id=uuid.uuid4())
    for bad in ({"status": "used"}, {"status": "discarded", "message_id": str(uuid.uuid4())}):
        with pytest.raises(ValidationError):
            SuggestionDecision.model_validate(bad)
