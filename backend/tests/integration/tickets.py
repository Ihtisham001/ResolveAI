"""Test helpers for the P3-T2 ticket tables.

``create_ticket_rows`` writes one row in every ticket table for an organisation made by
``identity.create_org``, as the runtime app role (RLS and grants apply as in production).
Organisations made that way bypass the signup service, so they get their category and sequence
here.
"""

import hashlib
import secrets
import uuid

from app.core.ids import uuid7
from tests.integration.conftest import StackUrls
from tests.integration.identity import Org, as_app
from tests.integration.security.registry import harness_model_id

# Extra row the harness needs: a ticket without feedback (feedback is one per ticket).
SPARE_TICKET = "_spare_ticket"
TICKET_CUSTOMER = "_ticket_customer"


def sha256() -> bytes:
    return hashlib.sha256(secrets.token_bytes(16)).digest()


def storage_key() -> str:
    return f"probe/{secrets.token_hex(16)}"


def reference() -> str:
    return f"PROBE-{secrets.randbelow(10**9):09d}"


def create_ticket_rows(urls: StackUrls, org: Org) -> dict[str, uuid.UUID]:
    """One row per ticket table (plus a spare ticket); returns table -> row key."""
    category, ticket, spare, message = uuid7(), uuid7(), uuid7(), uuid7()
    attachment, event, feedback, notification = uuid7(), uuid7(), uuid7(), uuid7()
    analysis, link, article, chunk, suggestion = uuid7(), uuid7(), uuid7(), uuid7(), uuid7()
    sla_policy = uuid7()
    insight = uuid7()
    import_job, import_issue = uuid7(), uuid7()
    # The tickets' own customer, so the organisation's fixture customer stays unreferenced
    # (deletable: the harness's DELETE positive control).
    customer = uuid7()
    with as_app(urls, org.id) as conn:
        conn.execute(
            "INSERT INTO customers (id, organization_id, email, full_name) "
            "VALUES (%s, %s, %s, 'Tess Ticket')",
            (customer, org.id, f"tess-{secrets.token_hex(4)}@example.test"),
        )
        conn.execute(
            "INSERT INTO ticket_categories (id, organization_id, key, name, ml_label) "
            "VALUES (%s, %s, 'payment_issues', 'Payment Issues', 'payment_issues')",
            (category, org.id),
        )
        conn.execute(
            "INSERT INTO ticket_sequences (organization_id, prefix) VALUES (%s, 'PROBE')",
            (org.id,),
        )
        for ticket_id in (ticket, spare):
            conn.execute(
                "INSERT INTO tickets (id, organization_id, reference, customer_id, subject, "
                "description, category_id, category_source, assignee_id) "
                "VALUES (%s, %s, %s, %s, 'Cannot export invoices', "
                "'Clicking export does nothing at all.', %s, 'agent', %s)",
                (ticket_id, org.id, reference(), customer, category, org.admin_id),
            )
        conn.execute(
            "INSERT INTO ticket_messages (id, organization_id, ticket_id, author_user_id, "
            "author_type, body) VALUES (%s, %s, %s, %s, 'customer', 'Any update?')",
            (message, org.id, ticket, org.customer_user_id),
        )
        conn.execute(
            "INSERT INTO attachments (id, organization_id, ticket_id, message_id, storage_key, "
            "original_filename, content_type, size_bytes, sha256, uploaded_by) "
            "VALUES (%s, %s, %s, %s, %s, 'log.txt', 'text/plain', 12, %s, %s)",
            (attachment, org.id, ticket, message, storage_key(), sha256(), org.customer_user_id),
        )
        conn.execute(
            "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_user_id, "
            "actor_type, event_type, to_value) VALUES (%s, %s, %s, %s, 'user', 'created', "
            '\'{"status": "open"}\')',
            (event, org.id, ticket, org.customer_user_id),
        )
        conn.execute(
            "INSERT INTO customer_feedback (id, organization_id, ticket_id, customer_id, rating) "
            "VALUES (%s, %s, %s, %s, 5)",
            (feedback, org.id, ticket, customer),
        )
        conn.execute(
            "INSERT INTO ticket_ai_analyses (id, organization_id, ticket_id, reason, status, "
            "error, latency_ms) VALUES (%s, %s, %s, 'created', 'failed', 'probe', 0)",
            (analysis, org.id, ticket),
        )
        # P6-T1: the harness's own inactive model row (never loaded).
        conn.execute(
            "INSERT INTO ticket_embeddings (ticket_id, organization_id, model_id, embedding) "
            "VALUES (%s, %s, %s, array_fill(0.05::real, ARRAY[384])::vector)",
            (ticket, org.id, harness_model_id()),
        )
        # P6-T3: a confirmed duplicate link between the two tickets.
        conn.execute(
            "INSERT INTO ticket_links (id, organization_id, source_ticket_id, target_ticket_id, "
            "link_type, status, origin, decided_by, decided_at) "
            "VALUES (%s, %s, %s, %s, 'duplicate', 'confirmed', 'manual', %s, now())",
            (link, org.id, ticket, spare, org.admin_id),
        )
        # P7-T1: a draft article.
        conn.execute(
            "INSERT INTO knowledge_articles (id, organization_id, title, body_markdown, "
            "author_id, updated_by) VALUES (%s, %s, 'Returns', 'Within 30 days.', %s, %s)",
            (article, org.id, org.admin_id, org.admin_id),
        )
        # P7-T2: one chunk of it (the harness's inactive model).
        conn.execute(
            "INSERT INTO knowledge_chunks (id, organization_id, article_id, article_version, "
            "chunk_index, heading_path, content, token_count, embedding, model_id) "
            "VALUES (%s, %s, %s, 1, 0, '', 'Within 30 days.', 4, "
            "array_fill(0.05::real, ARRAY[384])::vector, %s)",
            (chunk, org.id, article, harness_model_id()),
        )
        # P7-T5: one reply suggestion (no model run).
        conn.execute(
            "INSERT INTO ai_response_suggestions (id, organization_id, ticket_id, requested_by, "
            "query_text, outcome, llm_model, prompt_version, latency_ms) "
            "VALUES (%s, %s, %s, %s, 'Export?', 'llm_unavailable', 'none', 'reply-v1', 1)",
            (suggestion, org.id, ticket, org.admin_id),
        )
        # P9-T3: a profile and a skill (the customer user: the admin stays free for INSERT probes).
        conn.execute(
            "INSERT INTO agent_profiles (user_id, organization_id, is_available) "
            "VALUES (%s, %s, false)",
            (org.customer_user_id, org.id),
        )
        conn.execute(
            "INSERT INTO agent_skills (user_id, category_id, organization_id) VALUES (%s, %s, %s)",
            (org.customer_user_id, category, org.id),
        )
        # P10: a day's metrics for the category (its scope key is unique to this organisation)
        # and an insight.
        conn.execute(
            "INSERT INTO daily_ticket_metrics (organization_id, metric_date, scope_key, "
            "category_id, tickets_created) VALUES (%s, '2026-12-01', %s, %s, 3)",
            (org.id, str(category), category),
        )
        conn.execute(
            "INSERT INTO business_insights (id, organization_id, insight_type, metric, scope_key, "
            "current_start, current_end, baseline_start, baseline_end, current_value, "
            "baseline_value, score, evidence, narrative, detector_version) VALUES (%s, %s, "
            "'volume_spike', 'tickets_created', 'all', '2026-11-25', '2026-12-01', '2026-10-28', "
            "'2026-11-24', 40, 10, 5, '{}'::jsonb, 'Tickets rose.', 'harness')",
            (insight, org.id),
        )
        # P11: a cancelled import job (its file dropped) and one stored row issue.
        conn.execute(
            "INSERT INTO import_jobs (id, organization_id, uploaded_by, original_filename, "
            "file_size, file_sha256, encoding, delimiter, headers, preview, total_rows, status) "
            "VALUES (%s, %s, %s, 'old.csv', 10, sha256('x'), 'utf-8', ',', '[]', '[]', 1, "
            "'cancelled')",
            (import_job, org.id, org.admin_id),
        )
        conn.execute(
            "INSERT INTO import_row_errors (id, organization_id, import_job_id, row_number, kind, "
            "errors, raw_row) VALUES (%s, %s, %s, 2, 'error', '[]', '{}')",
            (import_issue, org.id, import_job),
        )
        # P9-T1: an inactive SLA policy (affects no ticket).
        conn.execute(
            "INSERT INTO sla_policies (id, organization_id, name, priority, "
            "first_response_minutes, resolution_minutes, is_active) "
            "VALUES (%s, %s, 'Standard', 'medium', 60, 480, false)",
            (sla_policy, org.id),
        )
        conn.execute(
            "INSERT INTO notifications (id, organization_id, user_id, type, payload) "
            "VALUES (%s, %s, %s, 'ticket_assigned', '{}')",
            (notification, org.id, org.admin_id),
        )
    return {
        "ticket_categories": category,
        "ticket_sequences": org.id,  # keyed by organisation
        "tickets": ticket,
        "ticket_messages": message,
        "attachments": attachment,
        "ticket_events": event,
        "customer_feedback": feedback,
        "notifications": notification,
        "ticket_ai_analyses": analysis,
        "ticket_embeddings": ticket,  # keyed by its ticket
        "ticket_links": link,
        "knowledge_articles": article,
        "knowledge_chunks": chunk,
        "ai_response_suggestions": suggestion,
        "sla_policies": sla_policy,
        "daily_ticket_metrics": category,  # keyed by its category (unique to this organisation)
        "business_insights": insight,
        "import_jobs": import_job,
        "import_row_errors": import_issue,
        "agent_profiles": org.customer_user_id,  # keyed by its user
        "agent_skills": org.customer_user_id,  # one skill: keyed by its user
        SPARE_TICKET: spare,
        TICKET_CUSTOMER: customer,
    }
