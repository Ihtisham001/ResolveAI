"""Permission keys the application checks (SECURITY_DESIGN.md §3).

The database (``permissions`` table, seeded by migration 0002) is the source of truth for which
role holds which permission. This set only lists the keys that exist, so ``require()`` can reject
a misspelt key when a route is defined instead of silently denying every request.
``test_permission_catalogue_matches_the_database`` fails if the two drift apart.
"""

PERMISSIONS: frozenset[str] = frozenset(
    {
        "tickets.create",
        "tickets.read.own",
        "tickets.read.all",
        "tickets.update",
        "tickets.assign.self",
        "tickets.assign.any",
        "tickets.escalate",
        "messages.internal",
        "ai.view",
        "ai.suggest_reply",
        "kb.read",
        "kb.manage",
        "analytics.view",
        "insights.view",
        "users.manage",
        "settings.manage",
        "imports.manage",
        "audit.view",
        "ml.view",
    }
)
