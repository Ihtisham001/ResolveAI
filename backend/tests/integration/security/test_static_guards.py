"""Source scans that stop known ways of bypassing tenant isolation before they reach review.

A scan cannot prove isolation (RLS does that); it blocks patterns that are easy to write by
accident. Every exception is listed below with its reason, so adding one is a reviewed change.
"""

import ast
import re
from pathlib import Path

import pytest

import app

APP_DIR = Path(app.__file__).resolve().parent
MIGRATIONS_DIR = APP_DIR.parent / "migrations"

# (file relative to app/, function) -> why an unbound session is safe there.
UNBOUND_SESSION_ALLOWED = {
    ("core/database.py", "get_db_session"): "request session; TenantDb binds it before any SQL",
    ("modules/auth/service.py", "_login_failed"): "binds when the organisation is known; "
    "otherwise writes only a pre-auth audit row with organization_id NULL",
    ("modules/ai_triage/service.py", "active"): "reads only ml_models, the global model "
    "registry (no organisation, read-only for the app role)",
    ("modules/ai_triage/jobs.py", "sweep_unanalysed"): "calls only the SECURITY DEFINER "
    "ai_unanalysed_tickets(), which returns ids; each job then binds its organisation",
    ("modules/similarity/service.py", "active"): "reads only ml_models, the global model "
    "registry (no organisation, read-only for the app role)",
    ("modules/similarity/jobs.py", "sweep_unembedded"): "calls only the SECURITY DEFINER "
    "ai_unembedded_tickets(), which returns ids; each job then binds its organisation",
    ("modules/knowledge/jobs.py", "sweep_unindexed"): "calls only the SECURITY DEFINER "
    "kb_articles_to_index(), which returns ids; each job then binds its organisation",
    ("modules/sla/jobs.py", "sweep_sla"): "calls only the SECURITY DEFINER "
    "sla_attention_tickets(), which returns ids; record_alert then binds the organisation",
    ("modules/insights/pipeline.py", "run_insights"): "calls only the SECURITY DEFINER "
    "insight_organizations(), which returns ids; run_for_organization then binds each",
    ("modules/imports/jobs.py", "sweep_imports"): "calls only the SECURITY DEFINER "
    "stalled_import_jobs(), which returns ids; process_import then binds the organisation",
}
# (file, function) -> why session.get() (identity-map lookup without SQL) is safe there.
SESSION_GET_ALLOWED = {
    ("modules/auth/service.py", "refresh"): "session created and bound in the same block",
    ("modules/auth/service.py", "describe"): "session created and bound in the same block",
}
# Files that may open raw engine connections (outside TenantSession).
RAW_CONNECTION_ALLOWED = {"core/database.py", "modules/health/router.py"}

FORBIDDEN_SQL = re.compile(
    r"BYPASSRLS|DISABLE\s+ROW\s+LEVEL\s+SECURITY|NO\s+FORCE\s+ROW\s+LEVEL\s+SECURITY"
    r"|row_security\s*(=|TO)\s*off|SET\s+(SESSION\s+)?app\.org_id",
    re.IGNORECASE,
)


def python_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)


def rel(path: Path) -> str:
    return path.relative_to(APP_DIR).as_posix()


def functions(tree: ast.AST) -> list[ast.AsyncFunctionDef | ast.FunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]


def is_call_to(node: ast.AST, name: str) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return (isinstance(func, ast.Attribute) and func.attr == name) or (
        isinstance(func, ast.Name) and func.id == name
    )


def sessionmaker_blocks(
    function: ast.AsyncFunctionDef | ast.FunctionDef,
) -> list[tuple[str, list[ast.stmt]]]:
    blocks = []
    for node in ast.walk(function):
        if isinstance(node, ast.AsyncWith | ast.With):
            for item in node.items:
                if is_call_to(item.context_expr, "sessionmaker") and isinstance(
                    item.optional_vars, ast.Name
                ):
                    blocks.append((item.optional_vars.id, node.body))
    return blocks


def binds_first(session: str, body: list[ast.stmt]) -> bool:
    first = body[0]
    return (
        isinstance(first, ast.Expr)
        and is_call_to(first.value, "bind_tenant")
        and isinstance(first.value, ast.Call)
        and isinstance(first.value.args[0], ast.Name)
        and first.value.args[0].id == session
    )


def resolver_only(body: list[ast.stmt]) -> bool:
    """The block runs nothing but text() calls to the pre-auth SECURITY DEFINER resolvers."""
    sql = [
        node.args[0].value
        for stmt in body
        for node in ast.walk(stmt)
        if is_call_to(node, "text")
        and isinstance(node, ast.Call)
        and isinstance(node.args[0], ast.Constant)
    ]
    touches_orm = any(
        is_call_to(node, name)
        for stmt in body
        for node in ast.walk(stmt)
        for name in ("select", "update", "insert", "delete", "add", "get", "merge")
    )
    return bool(sql) and not touches_orm and all("auth_resolve_" in str(query) for query in sql)


def test_scan_covers_the_application() -> None:
    files = {rel(path) for path in python_files(APP_DIR)}
    assert {"core/tenancy.py", "core/repository.py", "modules/auth/service.py"} <= files


def test_every_session_is_bound_before_use_or_only_calls_resolvers() -> None:
    offenders = []
    for path in python_files(APP_DIR):
        for function in functions(ast.parse(path.read_text())):
            for session, body in sessionmaker_blocks(function):
                if binds_first(session, body) or resolver_only(body):
                    continue
                if (rel(path), function.name) not in UNBOUND_SESSION_ALLOWED:
                    offenders.append(f"{rel(path)}:{function.lineno} {function.name}")
    assert not offenders, (
        "sessions used without bind_tenant() as their first statement: " + ", ".join(offenders)
    )


def test_identity_map_lookups_are_only_used_on_freshly_bound_sessions() -> None:
    offenders = []
    for path in python_files(APP_DIR):
        for function in functions(ast.parse(path.read_text())):
            uses_get = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, ast.Name)
                and "session" in node.func.value.id
                for node in ast.walk(function)
            )
            if uses_get and (rel(path), function.name) not in SESSION_GET_ALLOWED:
                offenders.append(f"{rel(path)}:{function.lineno} {function.name}")
    assert not offenders, (
        "session.get() can answer from the identity map without SQL (so without RLS); use a "
        "TenantRepository.get() instead: " + ", ".join(offenders)
    )


def test_raw_connections_are_limited_to_reviewed_modules() -> None:
    offenders = sorted(
        rel(path)
        for path in python_files(APP_DIR)
        if re.search(r"\.engine\.(connect|begin)\(", path.read_text())
        and rel(path) not in RAW_CONNECTION_ALLOWED
    )
    assert not offenders, offenders


def test_the_tenant_setting_is_only_ever_transaction_local() -> None:
    """Every SQL statement (text()) that calls set_config passes is_local = true."""
    hits = []
    for path in python_files(APP_DIR):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                is_call_to(node, "text")
                and isinstance(node, ast.Call)
                and isinstance(node.args[0], ast.Constant)
                and "set_config" in str(node.args[0].value)
            ):
                hits.append((rel(path), str(node.args[0].value).replace(" ", "")))
    assert hits, "the tenancy hook was not found: the scan is broken"
    assert all(sql.endswith(",true)") for _, sql in hits), hits


@pytest.mark.parametrize("root", [APP_DIR, MIGRATIONS_DIR], ids=["app", "migrations"])
def test_no_code_switches_row_level_security_off(root: Path) -> None:
    offenders = [
        f"{path.relative_to(root.parent).as_posix()}: {match.group(0)}"
        for path in python_files(root)
        for match in FORBIDDEN_SQL.finditer(path.read_text())
    ]
    assert not offenders, offenders
