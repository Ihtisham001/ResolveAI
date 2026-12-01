"""Regression tests: database errors must never put data values (e.g. customer emails) into logs.

Covers both leak channels:
1. SQLAlchemy's ``[parameters: ...]`` section (closed by ``hide_parameters=True``).
2. PostgreSQL's own message text, which can quote values (``DETAIL: Key (email)=(...)``,
   ``invalid input syntax for type uuid: "..."``). Closed by the sanitised logging in
   ``app.core.errors``.
"""

import json
import logging
from collections.abc import Iterator
from contextlib import ExitStack

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import StatementError

from app.core.database import Database, DbSession, create_migration_engine
from app.main import create_app
from tests.conftest import make_settings
from tests.integration.conftest import StackUrls, libpq_dsn

pytestmark = pytest.mark.integration

# Built at runtime so the value never appears in source code (tracebacks quote source lines).
TEST_EMAIL = "jane.regression" + "@example.com"
LOG_TABLE = "_log_probe"

FAILURES = {
    # kind: (SQL, expected SQLSTATE, expected database error class)
    "parameter_bound": ("SELECT CAST(:v AS text), 1/0", "22012", "DivisionByZero"),
    "value_in_server_message": ("SELECT CAST(:v AS uuid)", "22P02", "InvalidTextRepresentation"),
    "unique_violation_detail": (
        f"INSERT INTO {LOG_TABLE} (email) VALUES (:v), (:v)",
        "23505",
        "UniqueViolation",
    ),
}


@pytest.fixture(scope="module")
def log_table(urls: StackUrls, migrated: None) -> Iterator[str]:
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {LOG_TABLE}")
        conn.execute(f"CREATE TABLE {LOG_TABLE} (email text CONSTRAINT uq_log_probe_email UNIQUE)")
    yield LOG_TABLE
    with psycopg.connect(libpq_dsn(urls.owner_db), autocommit=True) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {LOG_TABLE}")


def json_logs(output: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


@pytest.fixture
def run_failure(
    urls: StackUrls, log_table: str, capsys: pytest.CaptureFixture[str]
) -> Iterator[object]:
    """Call an endpoint that fails in the database while carrying TEST_EMAIL; return the
    response and everything written to the logs.

    The app is created lazily inside the test body: its log handler binds to the stdout
    capture that is active at creation time, which must be the test's (not the setup's).
    """
    stack = ExitStack()
    clients: list[TestClient] = []

    def client() -> TestClient:
        if not clients:
            app = create_app(
                make_settings(database_url=urls.app_db, redis_url=urls.redis, log_json=True)
            )

            @app.get("/_test/fail/{kind}")
            async def fail(kind: str, value: str, session: DbSession) -> None:
                await session.execute(text(FAILURES[kind][0]), {"v": value})

            @app.get("/_test/fail-wrapped")
            async def fail_wrapped(value: str, session: DbSession) -> None:
                try:
                    await session.execute(
                        text(FAILURES["unique_violation_detail"][0]), {"v": value}
                    )
                except Exception as exc:
                    raise RuntimeError("could not register customer") from exc

            clients.append(stack.enter_context(TestClient(app, raise_server_exceptions=False)))
        return clients[0]

    def call(path: str) -> tuple[object, str]:
        test_client = client()
        capsys.readouterr()
        response = test_client.get(path, params={"value": TEST_EMAIL})
        output = capsys.readouterr().out
        # Guard against vacuous passes: the request must have produced log output.
        assert '"event": "request_completed"' in output, "log capture is not working"
        return response, output

    with stack:
        yield call


@pytest.mark.parametrize("kind", list(FAILURES))
def test_database_error_logs_contain_no_data_values(run_failure: object, kind: str) -> None:
    response, output = run_failure(f"/_test/fail/{kind}")  # type: ignore[operator]

    assert response.status_code == 500
    assert TEST_EMAIL not in response.text
    assert TEST_EMAIL not in output, f"{kind}: email leaked into logs"
    assert "jane.regression" not in output


@pytest.mark.parametrize("kind", list(FAILURES))
def test_database_error_logs_keep_useful_diagnostics(run_failure: object, kind: str) -> None:
    sql, sqlstate, db_error = FAILURES[kind]
    response, output = run_failure(f"/_test/fail/{kind}")  # type: ignore[operator]

    errors = [log for log in json_logs(output) if log.get("event") == "unhandled_exception"]
    assert len(errors) == 1
    log = errors[0]
    assert log["level"] == "error"
    assert log["request_id"] == response.headers["X-Request-ID"]
    assert log["sqlstate"] == sqlstate
    assert log["db_error"] == db_error
    assert log["sql"] == sql.replace(":v", "%(v)s")  # statement kept, placeholders only
    assert "fail" in str(log["stack"])  # stack frames point at the failing endpoint
    assert "exception" not in log  # no raw exception text (it can quote values)


def test_unique_violation_names_constraint_and_table_not_value(run_failure: object) -> None:
    _, output = run_failure("/_test/fail/unique_violation_detail")  # type: ignore[operator]

    log = next(item for item in json_logs(output) if item.get("event") == "unhandled_exception")
    assert log["constraint"] == "uq_log_probe_email"
    assert log["table"] == LOG_TABLE
    assert TEST_EMAIL not in output


def test_database_error_wrapped_in_another_exception_is_still_sanitised(
    run_failure: object,
) -> None:
    response, output = run_failure("/_test/fail-wrapped")  # type: ignore[operator]

    assert response.status_code == 500
    assert TEST_EMAIL not in output
    log = next(item for item in json_logs(output) if item.get("event") == "unhandled_exception")
    assert log["exc_type"] == "RuntimeError"
    assert log["sqlstate"] == "23505"


async def _failing_statement_error(urls: StackUrls) -> StatementError:
    db = Database(urls.app_db)
    try:
        async with db.sessionmaker() as session:
            try:
                await session.execute(text("SELECT CAST(:v AS text), 1/0"), {"v": TEST_EMAIL})
            except StatementError as exc:
                return exc
    finally:
        await db.dispose()
    raise AssertionError("expected the statement to fail")


@pytest.mark.anyio
async def test_engine_hides_parameters_in_exception_messages(urls: StackUrls) -> None:
    message = str(await _failing_statement_error(urls))

    assert TEST_EMAIL not in message
    assert "[SQL parameters hidden due to hide_parameters=True]" in message
    assert "SELECT CAST(%(v)s AS text), 1/0" in message  # statement still available


@pytest.mark.anyio
async def test_sqlalchemy_statement_logging_hides_parameters(
    urls: StackUrls, caplog: pytest.LogCaptureFixture
) -> None:
    """Even if SQL logging is switched on (e.g. while debugging), values stay hidden."""
    db = Database(urls.app_db)
    try:
        with caplog.at_level(logging.INFO, logger="sqlalchemy.engine"):
            async with db.sessionmaker() as session:
                result = await session.execute(text("SELECT CAST(:v AS text)"), {"v": TEST_EMAIL})
                assert result.scalar_one() == TEST_EMAIL  # normal queries are unaffected
    finally:
        await db.dispose()

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "SELECT CAST(%(v)s AS text)" in logged
    assert TEST_EMAIL not in logged


@pytest.mark.anyio
async def test_migration_engine_hides_parameters(urls: StackUrls) -> None:
    """The Alembic (owner role) engine must hide values too: data migrations can fail on rows."""
    engine = create_migration_engine(urls.owner_db)
    try:
        async with engine.connect() as conn:
            with pytest.raises(StatementError) as caught:
                await conn.execute(text("SELECT CAST(:v AS text), 1/0"), {"v": TEST_EMAIL})
    finally:
        await engine.dispose()

    message = str(caught.value)
    assert TEST_EMAIL not in message
    assert "[SQL parameters hidden due to hide_parameters=True]" in message
    assert "SELECT CAST(%(v)s AS text), 1/0" in message
