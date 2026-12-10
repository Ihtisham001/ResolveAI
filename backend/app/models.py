"""Imports every ORM model module so ``Base.metadata`` is complete.

Used by Alembic (``migrations/env.py``) and by the schema drift test. Add new model modules here.
"""

from app.core.database import Base
from app.modules.ai_triage.models import TicketAiAnalysis
from app.modules.assignment.models import AgentProfile, AgentSkill
from app.modules.assistant.models import ResponseSuggestion
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthSession, Invitation
from app.modules.customers.models import Customer
from app.modules.imports.models import ImportJob, ImportRowError
from app.modules.insights.models import BusinessInsight, DailyTicketMetric
from app.modules.knowledge.models import KnowledgeArticle, KnowledgeChunk
from app.modules.ml_models.models import MlModel
from app.modules.notifications.models import Notification
from app.modules.organizations.models import Organization
from app.modules.similarity.models import TicketEmbedding, TicketLink
from app.modules.sla.models import SlaPolicy
from app.modules.tickets.models import (
    Attachment,
    CustomerFeedback,
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
    TicketSequence,
)
from app.modules.users.models import Permission, Role, User, role_permissions

__all__ = [
    "AgentProfile",
    "AgentSkill",
    "Attachment",
    "AuditLog",
    "AuthSession",
    "Base",
    "BusinessInsight",
    "Customer",
    "CustomerFeedback",
    "DailyTicketMetric",
    "ImportJob",
    "ImportRowError",
    "Invitation",
    "KnowledgeArticle",
    "KnowledgeChunk",
    "MlModel",
    "Notification",
    "Organization",
    "Permission",
    "ResponseSuggestion",
    "Role",
    "SlaPolicy",
    "Ticket",
    "TicketAiAnalysis",
    "TicketCategory",
    "TicketEmbedding",
    "TicketEvent",
    "TicketLink",
    "TicketMessage",
    "TicketSequence",
    "User",
    "role_permissions",
]
