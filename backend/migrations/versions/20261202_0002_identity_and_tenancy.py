"""Identity and tenancy: organisations, RBAC, users, customers, sessions, invitations, audit log.

P2-T1 (docs/DATABASE_DESIGN.md §3.1, §3.4, §5; docs/SECURITY_DESIGN.md §2, §3, §8).

Security model created here:

* **Row-Level Security** (ENABLE + FORCE) on every organisation-owned table. A session sees and
  writes only rows of the organisation set transaction-locally in ``app.org_id`` (P1-T4); with no
  organisation set it sees nothing.
* **Composite foreign keys** ``(organization_id, x_id) -> users(organization_id, id)`` make
  cross-organisation references a constraint violation. A trigger does the same for role
  assignments, because system roles (shared by all organisations) have no organisation.
* **Least privilege for the app role** (``resolveai_app``): read-only on the RBAC catalogue, no
  DELETE on organisations/users (soft delete via ``users.status``), append-only audit log.
* **Pre-authentication resolvers**: three SECURITY DEFINER functions map a public slug or a token
  hash to an organisation id (nothing else). The app then binds that organisation and continues
  under normal RLS. They are the only cross-organisation read path, and only the owner role
  (which runs them) has the matching SELECT policies.
* **Seeds**: the permission catalogue and the three system roles with the default permission
  matrix (SECURITY_DESIGN.md §3).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.ids import uuid7
from app.core.tenancy import tenant_rls_statements

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "resolveai_app"
CURRENT_ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"

# Permission catalogue: SECURITY_DESIGN.md §3 (the "update / assign.self / escalate" row is three
# permissions; "users.manage, settings.manage, ..." is five).
PERMISSIONS: dict[str, str] = {
    "tickets.create": "Create tickets",
    "tickets.read.own": "Read own tickets",
    "tickets.read.all": "Read all tickets of the organisation",
    "tickets.update": "Update tickets",
    "tickets.assign.self": "Assign tickets to oneself",
    "tickets.assign.any": "Assign tickets to any agent",
    "tickets.escalate": "Escalate tickets",
    "messages.internal": "Read and write internal notes",
    "ai.view": "View AI analyses",
    "ai.suggest_reply": "Request AI reply suggestions",
    "kb.read": "Read knowledge base articles",
    "kb.manage": "Manage knowledge base articles",
    "analytics.view": "View analytics",
    "insights.view": "View business insights",
    "users.manage": "Manage users, roles and invitations",
    "settings.manage": "Manage organisation settings",
    "imports.manage": "Run ticket imports",
    "audit.view": "View the audit log",
    "ml.view": "View ML model monitoring",
}

_AGENT = [
    "tickets.read.all",
    "tickets.update",
    "tickets.assign.self",
    "tickets.escalate",
    "messages.internal",
    "ai.view",
    "ai.suggest_reply",
    "kb.read",
]
SYSTEM_ROLES: dict[str, tuple[str, list[str]]] = {
    "customer": ("Customer", ["tickets.create", "tickets.read.own"]),
    "agent": ("Agent", _AGENT),
    "admin": (
        "Admin",
        [
            *_AGENT,
            "tickets.assign.any",
            "kb.manage",
            "analytics.view",
            "insights.view",
            "users.manage",
            "settings.manage",
            "imports.manage",
            "audit.view",
            "ml.view",
        ],
    ),
}

TENANT_TABLES = ("users", "customers", "auth_sessions", "invitations")
UPDATED_AT_TABLES = ("organizations", "roles", "users", "customers")


def upgrade() -> None:
    # ------------------------------------------------------------------ helper trigger functions
    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            NEW.updated_at := now();
            RETURN NEW;
        END $$
        """
    )
    # Runs as the invoking role, so under the app role it sees only system roles and the
    # session's own organisation's roles (RLS): another organisation's role is "not found".
    op.execute(
        """
        CREATE FUNCTION enforce_role_in_organization() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
        DECLARE role_org uuid;
        BEGIN
            SELECT r.organization_id INTO role_org FROM roles r WHERE r.id = NEW.role_id;
            IF NOT FOUND OR (role_org IS NOT NULL AND role_org <> NEW.organization_id) THEN
                RAISE EXCEPTION 'role is not available in this organisation'
                    USING ERRCODE = 'foreign_key_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION reject_audit_log_change() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only'
                USING ERRCODE = 'insufficient_privilege';
        END $$
        """
    )

    # ---------------------------------------------------------------------------------- tables
    op.execute(
        r"""
        CREATE TABLE organizations (
            id uuid NOT NULL,
            name text NOT NULL,
            slug citext NOT NULL,
            timezone text DEFAULT 'UTC' NOT NULL,
            settings jsonb DEFAULT '{}'::jsonb NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_organizations PRIMARY KEY (id),
            CONSTRAINT uq_organizations_slug UNIQUE (slug),
            CONSTRAINT ck_organizations_slug_format CHECK (slug::text ~ '^[a-z0-9-]{3,40}$'),
            CONSTRAINT ck_organizations_name_length
                CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
            CONSTRAINT ck_organizations_timezone_length
                CHECK (char_length(timezone) BETWEEN 1 AND 64),
            CONSTRAINT ck_organizations_settings_is_object
                CHECK (jsonb_typeof(settings) = 'object')
        );

        CREATE TABLE permissions (
            id uuid NOT NULL,
            key text NOT NULL,
            description text NOT NULL,
            CONSTRAINT pk_permissions PRIMARY KEY (id),
            CONSTRAINT uq_permissions_key UNIQUE (key),
            CONSTRAINT ck_permissions_key_format CHECK (key ~ '^[a-z_]+(\.[a-z_]+){1,3}$')
        );

        CREATE TABLE roles (
            id uuid NOT NULL,
            organization_id uuid,
            key text NOT NULL,
            name text NOT NULL,
            is_system boolean DEFAULT false NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_roles PRIMARY KEY (id),
            CONSTRAINT uq_roles_organization_id_key
                UNIQUE NULLS NOT DISTINCT (organization_id, key),
            CONSTRAINT ck_roles_key_format CHECK (key ~ '^[a-z][a-z0-9_]{1,39}$'),
            CONSTRAINT ck_roles_name_length CHECK (char_length(btrim(name)) BETWEEN 1 AND 100),
            CONSTRAINT ck_roles_system_roles_are_shared
                CHECK (is_system = (organization_id IS NULL)),
            CONSTRAINT fk_roles_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id)
        );

        CREATE TABLE role_permissions (
            role_id uuid NOT NULL,
            permission_id uuid NOT NULL,
            CONSTRAINT pk_role_permissions PRIMARY KEY (role_id, permission_id),
            CONSTRAINT fk_role_permissions_role_id_roles
                FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE CASCADE,
            CONSTRAINT fk_role_permissions_permission_id_permissions
                FOREIGN KEY (permission_id) REFERENCES permissions (id) ON DELETE CASCADE
        );
        CREATE INDEX ix_role_permissions_permission_id ON role_permissions (permission_id);

        CREATE TABLE users (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            email citext NOT NULL,
            password_hash text NOT NULL,
            full_name text NOT NULL,
            role_id uuid NOT NULL,
            status text DEFAULT 'active' NOT NULL,
            failed_login_count integer DEFAULT 0 NOT NULL,
            locked_until timestamptz,
            last_login_at timestamptz,
            permissions_version integer DEFAULT 1 NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_users PRIMARY KEY (id),
            CONSTRAINT uq_users_organization_id_email UNIQUE (organization_id, email),
            CONSTRAINT uq_users_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT ck_users_email_format
                CHECK (char_length(email::text) <= 254 AND strpos(email::text, '@') > 1),
            CONSTRAINT ck_users_password_hash_is_argon2id
                CHECK (password_hash ~ '^\$argon2id\$v=[0-9]+\$[^$]+\$[^$]+\$[^$]+$'),
            CONSTRAINT ck_users_full_name_length
                CHECK (char_length(btrim(full_name)) BETWEEN 1 AND 200),
            CONSTRAINT ck_users_status_valid CHECK (status IN ('active', 'disabled')),
            CONSTRAINT ck_users_failed_login_count_non_negative CHECK (failed_login_count >= 0),
            CONSTRAINT ck_users_permissions_version_positive CHECK (permissions_version >= 1),
            CONSTRAINT fk_users_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_users_role_id_roles FOREIGN KEY (role_id) REFERENCES roles (id)
        );
        CREATE INDEX ix_users_role_id ON users (role_id);

        CREATE TABLE customers (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            user_id uuid,
            email citext,
            full_name text,
            phone text,
            external_ref text,
            created_at timestamptz DEFAULT now() NOT NULL,
            updated_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_customers PRIMARY KEY (id),
            CONSTRAINT uq_customers_organization_id_email UNIQUE (organization_id, email),
            CONSTRAINT uq_customers_organization_id_external_ref
                UNIQUE (organization_id, external_ref),
            CONSTRAINT uq_customers_user_id UNIQUE (user_id),
            CONSTRAINT uq_customers_organization_id_id UNIQUE (organization_id, id),
            CONSTRAINT fk_customers_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_customers_organization_id_user_id_users
                FOREIGN KEY (organization_id, user_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_customers_email_format CHECK (
                email IS NULL OR (char_length(email::text) <= 254 AND strpos(email::text, '@') > 1)
            ),
            CONSTRAINT ck_customers_identifiable
                CHECK (email IS NOT NULL OR external_ref IS NOT NULL),
            CONSTRAINT ck_customers_full_name_length
                CHECK (full_name IS NULL OR char_length(full_name) <= 200),
            CONSTRAINT ck_customers_phone_length
                CHECK (phone IS NULL OR char_length(phone) <= 50),
            CONSTRAINT ck_customers_external_ref_length
                CHECK (external_ref IS NULL OR char_length(external_ref) BETWEEN 1 AND 200)
        );

        CREATE TABLE auth_sessions (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            user_id uuid NOT NULL,
            refresh_token_hash bytea NOT NULL,
            family_id uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            user_agent text,
            ip inet,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_auth_sessions PRIMARY KEY (id),
            CONSTRAINT uq_auth_sessions_refresh_token_hash UNIQUE (refresh_token_hash),
            CONSTRAINT fk_auth_sessions_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_auth_sessions_organization_id_user_id_users
                FOREIGN KEY (organization_id, user_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_auth_sessions_refresh_token_hash_is_sha256
                CHECK (octet_length(refresh_token_hash) = 32),
            CONSTRAINT ck_auth_sessions_expires_after_creation CHECK (expires_at > created_at),
            CONSTRAINT ck_auth_sessions_user_agent_length
                CHECK (user_agent IS NULL OR char_length(user_agent) <= 512)
        );
        CREATE INDEX ix_auth_sessions_user_id ON auth_sessions (user_id) WHERE revoked_at IS NULL;
        CREATE INDEX ix_auth_sessions_family_id ON auth_sessions (family_id);

        CREATE TABLE invitations (
            id uuid NOT NULL,
            organization_id uuid NOT NULL,
            email citext NOT NULL,
            role_id uuid NOT NULL,
            token_hash bytea NOT NULL,
            invited_by uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            accepted_at timestamptz,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_invitations PRIMARY KEY (id),
            CONSTRAINT uq_invitations_token_hash UNIQUE (token_hash),
            CONSTRAINT fk_invitations_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_invitations_role_id_roles FOREIGN KEY (role_id) REFERENCES roles (id),
            CONSTRAINT fk_invitations_organization_id_invited_by_users
                FOREIGN KEY (organization_id, invited_by) REFERENCES users (organization_id, id),
            CONSTRAINT ck_invitations_token_hash_is_sha256 CHECK (octet_length(token_hash) = 32),
            CONSTRAINT ck_invitations_email_format
                CHECK (char_length(email::text) <= 254 AND strpos(email::text, '@') > 1),
            CONSTRAINT ck_invitations_expires_after_creation CHECK (expires_at > created_at),
            CONSTRAINT ck_invitations_accepted_before_expiry
                CHECK (accepted_at IS NULL OR accepted_at <= expires_at)
        );
        CREATE INDEX ix_invitations_organization_id_email ON invitations (organization_id, email);
        CREATE INDEX ix_invitations_role_id ON invitations (role_id);

        CREATE TABLE audit_logs (
            id uuid NOT NULL,
            organization_id uuid,
            actor_user_id uuid,
            action text NOT NULL,
            entity_type text,
            entity_id uuid,
            ip inet,
            metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT pk_audit_logs PRIMARY KEY (id),
            CONSTRAINT fk_audit_logs_organization_id_organizations
                FOREIGN KEY (organization_id) REFERENCES organizations (id),
            CONSTRAINT fk_audit_logs_organization_id_actor_user_id_users
                FOREIGN KEY (organization_id, actor_user_id) REFERENCES users (organization_id, id),
            CONSTRAINT ck_audit_logs_action_format CHECK (action ~ '^[a-z][a-z0-9_.]{2,63}$'),
            CONSTRAINT ck_audit_logs_entity_type_format
                CHECK (entity_type IS NULL OR entity_type ~ '^[a-z][a-z0-9_]{1,63}$'),
            CONSTRAINT ck_audit_logs_entity_id_has_type
                CHECK (entity_id IS NULL OR entity_type IS NOT NULL),
            CONSTRAINT ck_audit_logs_actor_has_organization
                CHECK (actor_user_id IS NULL OR organization_id IS NOT NULL),
            CONSTRAINT ck_audit_logs_metadata_is_object CHECK (jsonb_typeof(metadata) = 'object'),
            CONSTRAINT ck_audit_logs_metadata_has_no_sensitive_keys CHECK (NOT (metadata @?
                '$.** ? (@.type() == "object").keyvalue() ? (@.key like_regex "pass(word|wd)?|secret|token|api_?key|authori[sz]ation|cookie" flag "i")'))
        );
        CREATE INDEX ix_audit_logs_organization_id_created_at
            ON audit_logs (organization_id, created_at DESC);
        CREATE INDEX ix_audit_logs_actor_user_id ON audit_logs (actor_user_id);
        """  # noqa: E501
    )

    # -------------------------------------------------------------------------------- triggers
    for table in UPDATED_AT_TABLES:
        op.execute(
            f"CREATE TRIGGER set_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
    for table in ("users", "invitations"):
        op.execute(
            f"CREATE TRIGGER enforce_role_in_organization "
            f"BEFORE INSERT OR UPDATE OF role_id, organization_id ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION enforce_role_in_organization()"
        )
    op.execute(
        "CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION reject_audit_log_change()"
    )
    op.execute(
        "CREATE TRIGGER audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_log_change()"
    )

    # ---------------------------------------------------------------------- row-level security
    for statement in tenant_rls_statements("organizations", column="id"):
        op.execute(statement)
    for table in TENANT_TABLES:
        for statement in tenant_rls_statements(table):
            op.execute(statement)

    # RBAC: everyone reads system roles and their own organisation's roles; nobody but the owner
    # (migrations) writes them. role_permissions inherits visibility from roles.
    for table in ("roles", "role_permissions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY maintained_by_migrations ON {table} "
            "FOR ALL TO CURRENT_USER USING (true) WITH CHECK (true)"
        )
    op.execute(
        "CREATE POLICY visible_roles ON roles FOR SELECT "
        f"USING (organization_id IS NULL OR organization_id = {CURRENT_ORG})"
    )
    op.execute(
        "CREATE POLICY visible_role_permissions ON role_permissions FOR SELECT "
        "USING (EXISTS (SELECT 1 FROM roles r WHERE r.id = role_permissions.role_id))"
    )

    # Audit log: read own organisation only; insert for own organisation or pre-auth (NULL);
    # no UPDATE/DELETE policies at all.
    op.execute("ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY read_own_organization ON audit_logs FOR SELECT "
        f"USING (organization_id = {CURRENT_ORG})"
    )
    op.execute(
        "CREATE POLICY append_own_organization_or_preauth ON audit_logs FOR INSERT "
        f"WITH CHECK (organization_id IS NULL OR organization_id = {CURRENT_ORG})"
    )

    # The resolver functions below run as the owner. These policies let the owner (and only the
    # owner) read across organisations for those lookups. The owner could disable RLS on its own
    # tables anyway; the application role never gets these policies.
    for table in ("organizations", "auth_sessions", "invitations"):
        op.execute(
            f"CREATE POLICY owner_resolver_lookup ON {table} "
            "FOR SELECT TO CURRENT_USER USING (true)"
        )

    # ----------------------------------------------------------------------------- privileges
    # Default privileges (DB init script) grant the app SELECT, INSERT, UPDATE, DELETE.
    for table in ("permissions", "roles", "role_permissions"):
        op.execute(f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM {APP_ROLE}")
    for table in ("organizations", "users"):  # soft delete only (users.status)
        op.execute(f"REVOKE DELETE ON {table} FROM {APP_ROLE}")
    op.execute(f"REVOKE UPDATE, DELETE ON audit_logs FROM {APP_ROLE}")
    for function in (
        "set_updated_at()",
        "enforce_role_in_organization()",
        "reject_audit_log_change()",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")

    # ---------------------------------------------------------------- pre-auth resolver functions
    op.execute(
        """
        CREATE FUNCTION auth_resolve_organization(p_slug text)
        RETURNS TABLE (id uuid, name text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT o.id, o.name FROM organizations o WHERE o.slug = p_slug::citext
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION auth_resolve_session_organization(p_refresh_token_hash bytea)
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT s.organization_id FROM auth_sessions s
            WHERE s.refresh_token_hash = p_refresh_token_hash
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION auth_resolve_invitation_organization(p_token_hash bytea)
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT i.organization_id FROM invitations i WHERE i.token_hash = p_token_hash
        $$
        """
    )
    for function in (
        "auth_resolve_organization(text)",
        "auth_resolve_session_organization(bytea)",
        "auth_resolve_invitation_organization(bytea)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO {APP_ROLE}")

    # ------------------------------------------------------------------------------------ seeds
    # Bound parameters (rendered as literals in offline `--sql` mode), never string formatting.
    for key, description in PERMISSIONS.items():
        op.execute(
            sa.text(
                "INSERT INTO permissions (id, key, description) "
                "VALUES (CAST(:id AS uuid), :key, :description)"
            ).bindparams(id=str(uuid7()), key=key, description=description)
        )
    for key, (name, permissions) in SYSTEM_ROLES.items():
        unknown = set(permissions) - PERMISSIONS.keys()
        if unknown:
            raise ValueError(f"role {key} references unknown permissions: {sorted(unknown)}")
        role_id = str(uuid7())
        op.execute(
            sa.text(
                "INSERT INTO roles (id, organization_id, key, name, is_system) "
                "VALUES (CAST(:id AS uuid), NULL, :key, :name, true)"
            ).bindparams(id=role_id, key=key, name=name)
        )
        for permission in permissions:
            op.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_id, permission_id) "
                    "SELECT CAST(:role_id AS uuid), p.id FROM permissions p WHERE p.key = :key"
                ).bindparams(role_id=role_id, key=permission)
            )


def downgrade() -> None:
    for function in (
        "auth_resolve_invitation_organization(bytea)",
        "auth_resolve_session_organization(bytea)",
        "auth_resolve_organization(text)",
    ):
        op.execute(f"DROP FUNCTION {function}")
    for table in (
        "audit_logs",
        "invitations",
        "auth_sessions",
        "customers",
        "users",
        "role_permissions",
        "roles",
        "permissions",
        "organizations",
    ):
        op.execute(f"DROP TABLE {table}")
    for function in (
        "reject_audit_log_change()",
        "enforce_role_in_organization()",
        "set_updated_at()",
    ):
        op.execute(f"DROP FUNCTION {function}")
