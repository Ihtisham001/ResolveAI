"""Reply assistant evaluation by automatic checks only (P7-T4). Writes ml/reports/rag/.

    infra/scripts/rag-eval.sh   (needs Ollama with the model, and the test stack)

Every demo question (``ml/demo_kb/questions.jsonl``) becomes a ticket (subject = description =
the question) in a fresh organisation with the demo KB published and indexed, and goes through
the shipped ``ReplyAssistant`` with the local model (``qwen2.5:7b`` via Ollama, temperature 0.2,
seed 42). Nothing is tuned here: the sufficiency threshold comes from the retrieval evaluation.

Owner's decision (2026-12-07): **automatic checks only**; no faithfulness score is claimed and no
LLM judges another. Reported, per split:

* in scope: share answered (vs declined by the gate or by the model);
* out of scope: share declined (abstention), and what was answered anyway;
* of the answered drafts: citations valid, no uncited policy-like sentence, all checks passed, and
  whether a cited source belongs to an article the question expects (a grounding proxy);
* latency. Every draft is saved (``generation-drafts.jsonl``) so anyone can read them.
"""

import asyncio
import json
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import numpy as np

from app.core.database import Database
from app.core.tenancy import TenantContext, bind_tenant
from app.modules.assistant.llm import Ollama
from app.modules.assistant.service import SUFFICIENCY_THRESHOLD, ReplyAssistant
from app.modules.knowledge.search import QueryEmbedder
from tests.evaluation.kb_retrieval import (
    OUT,
    load_questions,
    setup_demo_kb,
    stack_urls,
    sync_models,
)
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_app, as_owner
from tests.integration.tickets import reference

MODEL = "qwen2.5:7b"
OLLAMA = "http://127.0.0.1:11434"
TIMEOUT = 180.0


def _share(flags: list[bool]) -> float | None:
    return float(np.mean(flags)) if flags else None


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    inside = [r for r in rows if r["in_scope"]]
    outside = [r for r in rows if not r["in_scope"]]
    answered_in = [r for r in inside if r["outcome"] == "answered"]
    answered_out = [r for r in outside if r["outcome"] == "answered"]
    answered = answered_in + answered_out

    def checks(group: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "drafts": len(group),
            "valid_citations": _share([not r["validation"]["invalid_citations"] for r in group]),
            "no_uncited_claims": _share([not r["validation"]["uncited_claims"] for r in group]),
            "all_checks_passed": _share([r["validation"]["ok"] for r in group]),
            "cites_something": _share([bool(r["validation"]["cited"]) for r in group]),
            # Of the drafts with an uncited policy-like sentence: how many cite a source elsewhere
            # (typically once, at the end of the paragraph).
            "flagged_but_cites_elsewhere": _share(
                [bool(r["validation"]["cited"]) for r in group if r["validation"]["uncited_claims"]]
            ),
        }

    return {
        "in_scope": {
            "questions": len(inside),
            "answered": _share([r["outcome"] == "answered" for r in inside]),
            "declined_by_gate": _share([r["declined_by"] == "gate" for r in inside]),
            "declined_by_model": _share([r["declined_by"] == "model" for r in inside]),
            "cites_expected_article": _share([r["cites_expected"] for r in answered_in]),
            "checks": checks(answered_in),
        },
        "out_of_scope": {
            "questions": len(outside),
            "declined": _share([r["outcome"] == "insufficient_context" for r in outside]),
            "declined_by_gate": _share([r["declined_by"] == "gate" for r in outside]),
            "declined_by_model": _share([r["declined_by"] == "model" for r in outside]),
            "answered": len(answered_out),
            "checks": checks(answered_out),
        },
        "all_answered": checks(answered),
        "latency_ms": {
            "median": float(np.median([r["latency_ms"] for r in rows])) if rows else None,
            "p90": float(np.percentile([r["latency_ms"] for r in rows], 90)) if rows else None,
        },
    }


async def _run(urls: StackUrls) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    directory = await sync_models(urls)
    database = Database(urls.app_db)
    org, slugs, _, _ = await setup_demo_kb(urls, database, directory)
    questions = load_questions()
    tickets: dict[str, uuid.UUID] = {}
    with as_app(urls, org.id) as conn:
        for question in questions:
            ticket_id = uuid.uuid4()
            tickets[question["id"]] = ticket_id
            conn.execute(
                "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, "
                "description) VALUES (%s, %s, %s, %s, %s, %s)",
                (ticket_id, org.id, reference(), org.customer_id, question["question"][:200],
                 question["question"]),
            )  # fmt: skip
    context = TenantContext(
        organization_id=org.id, user_id=org.admin_id, role="admin", session_id=uuid.uuid4(),
        permissions_version=1,
        permissions=frozenset({"ai.suggest_reply", "tickets.read.all", "kb.read"}),
    )  # fmt: skip
    embedder, llm = QueryEmbedder(directory), Ollama(OLLAMA, MODEL, TIMEOUT)
    rows: list[dict[str, Any]] = []
    try:
        for question in questions:
            async with database.sessionmaker() as session:
                bind_tenant(session, org.id)
                async with session.begin():
                    assistant = ReplyAssistant(session, context, embedder=embedder, llm=llm)
                    suggestion = await assistant.suggest(tickets[question["id"]])
            article_of = {s.number: slugs[s.article_id] for s in suggestion.sources}
            cited = suggestion.validation.cited if suggestion.validation else []
            declined_by = None
            if suggestion.outcome == "insufficient_context":
                best = max((s.similarity or 0.0 for s in suggestion.sources), default=0.0)
                declined_by = "gate" if best < SUFFICIENCY_THRESHOLD else "model"
            rows.append({
                "id": question["id"],
                "split": question["split"],
                "in_scope": question["in_scope"],
                "question": question["question"],
                "expected": question["expected"],
                "outcome": suggestion.outcome,
                "declined_by": declined_by,
                "draft": suggestion.draft,
                "sources": [f"[{s.number}] {article_of[s.number]} > {s.heading_path}"
                            for s in suggestion.sources],
                "validation": suggestion.validation.model_dump() if suggestion.validation else None,
                "cites_expected": any(article_of.get(n) in question["expected"] for n in cited),
                "latency_ms": suggestion.latency_ms,
            })  # fmt: skip
            print(f"{question['id']} {suggestion.outcome} {suggestion.latency_ms} ms", flush=True)
        if any(r["outcome"] == "llm_unavailable" for r in rows):
            raise RuntimeError("the model was unavailable for some questions: is Ollama running?")
    finally:
        with as_owner(urls, org.id) as conn:
            conn.execute("DELETE FROM knowledge_chunks WHERE organization_id = %s", (org.id,))
        await database.dispose()

    result = {
        "task": "P7-T4",
        "generated": datetime.now(UTC).date().isoformat(),
        "model": MODEL,
        "prompt_version": "reply-v1",
        "sufficiency_threshold": SUFFICIENCY_THRESHOLD,
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "results": {
            split: summarise([r for r in rows if split in (r["split"], "all")])
            for split in ("dev", "test", "all")
        },
    }
    return result, rows


def main() -> int:
    from tests.evaluation.rag_report import write

    urls = stack_urls()
    if urls is None:
        return 2
    result, rows = asyncio.run(_run(urls))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "generation.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    with (OUT / "generation-drafts.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    write(result, OUT)
    test = result["results"]["test"]
    print(
        f"test: in-scope answered {test['in_scope']['answered']}, out-of-scope declined "
        f"{test['out_of_scope']['declined']}, checks passed "
        f"{test['all_answered']['all_checks_passed']}; wrote {OUT}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
