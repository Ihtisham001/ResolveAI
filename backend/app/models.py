"""Imports every ORM model module so ``Base.metadata`` is complete.

Used by Alembic (``migrations/env.py``) and by the schema drift test. Add new model modules here.
"""

from app.core.database import Base
from app.modules.audit.models import AuditLog
from app.modules.auth.models import AuthSession, Invitation
from app.modules.customers.models import Customer
from app.modules.organizations.models import Organization
from app.modules.users.models import Permission, Role, User, role_permissions

__all__ = [
    "AuditLog",
    "AuthSession",
    "Base",
    "Customer",
    "Invitation",
    "Organization",
    "Permission",
    "Role",
    "User",
    "role_permissions",
]
