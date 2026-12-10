"""Historical import end to end (P11-T1 to P11-T3): API, dry run, import, rollback, isolation.

The worker's job is called directly (``process_import`` with a test ``ctx``), so every step is
deterministic. CSV parsing and row rules are unit-tested in tests/test_import_csv.py; the role
matrix and cross-organisation 404s of these routes are in the security harness.
"""

import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import Database
from app.main import create_app
from app.modules.auth.tokens import AccessTokenService
from app.modules.imports import csvfile, jobs, pipeline
from tests.auth_support import auth_settings
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_owner, scalar
from tests.integration.security.world import API, Org, build_org, expect

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

HEADER = "Ticket ID,Subject,Description,Customer Email,Customer Name,Status,Priority,Category,Created,Resolved\n"  # noqa: E501
ROWS = (
    "OLD-1,Card declined,My card was declined twice.,ann@example.com,Ann,resolved,urgent,Payment Issues,2025-03-14 09:30,2025-03-14 12:00\n"  # noqa: E501
    "OLD-2,Parcel late,Where is my parcel?,ann@example.com,Ann,open,,Delivery Issues,2025-03-20 10:00,\n"  # noqa: E501
    'OLD-3,=HYPERLINK("x"),Bad date row,bob@example.com,Bob,open,,,31/31/2025,\n'
    "OLD-1,Card declined again,Duplicate id in the file,cy@example.com,Cy,open,,,2025-03-21,\n"
)
CSV = (HEADER + ROWS).encode()


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def settings(urls: StackUrls, migrated: None) -> Settings:
    return auth_settings(
        database_url=urls.app_db, redis_url=urls.redis, auth_rate_limit_per_minute=100_000
    )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="https://testserver", raise_server_exceptions=False
    ) as test:
        queue = test.app.state.queue  # type: ignore[attr-defined]
        test.app.state.queue = None  # type: ignore[attr-defined]  # jobs are run by the tests
        yield test
        test.app.state.queue = queue  # type: ignore[attr-defined]  # closed at shutdown


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    database = Database.from_settings(settings)
    assert database is not None
    yield database
    await database.dispose()


@pytest.fixture
def org(client: TestClient, settings: Settings) -> Org:
    return build_org(client, AccessTokenService(settings), "imports")


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    async def enqueue_job(self, *args: Any, _job_id: str) -> object:
        self.jobs.append((*args, _job_id))
        return object()


def upload(
    client: TestClient,
    org: Org,
    content: bytes = CSV,
    code: int = 201,
    filename: str = "old-tickets.csv",
    media: str = "text/csv",
) -> dict[str, Any]:
    return expect(
        client.post(
            f"{API}/imports",
            params={"filename": filename},
            content=content,
            headers=org.admin.headers | {"Content-Type": media},
        ),
        code,
    )


def call(client: TestClient, org: Org, job: str, action: str, code: int = 202) -> dict[str, Any]:
    return expect(client.post(f"{API}/imports/{job}/{action}", headers=org.admin.headers), code)


def detail(client: TestClient, org: Org, job: str) -> dict[str, Any]:
    return expect(client.get(f"{API}/imports/{job}", headers=org.admin.headers), 200)


async def work(db: Database, org: Org, job: str, queue: FakeQueue | None = None) -> str:
    return await jobs.process_import({"db": db, "redis": queue}, str(org.id), job)


async def dry_run(client: TestClient, db: Database, org: Org, job: str) -> dict[str, Any]:
    assert call(client, org, job, "validate")["status"] == "validating"
    assert await work(db, org, job) == "ready"
    return detail(client, org, job)


def imported(urls: StackUrls, org: Org, job: str) -> list[tuple[Any, ...]]:
    with as_owner(urls, org.id) as conn:
        return conn.execute(
            "SELECT t.external_ref, t.status, t.priority, t.source, t.reference, t.created_at, "
            "c.email, (SELECT count(*) FROM ticket_messages m WHERE m.ticket_id = t.id), "
            "(SELECT count(*) FROM ticket_events e WHERE e.ticket_id = t.id "
            " AND e.event_type = 'created' AND e.actor_type = 'system'), t.sla_policy_id, "
            "t.assignee_id FROM tickets t JOIN customers c ON c.id = t.customer_id "
            "WHERE t.organization_id = %s AND t.import_job_id = %s ORDER BY t.external_ref",
            (org.id, job),
        ).fetchall()


async def test_upload_dry_run_import_and_report(
    client: TestClient, db: Database, org: Org, urls: StackUrls
) -> None:
    job = upload(client, org)
    assert job["status"] == "uploaded" and job["counts"]["total"] == 4
    assert job["mapping"]["customer_email"] == "Customer Email"
    assert job["mapping_problems"] == [] and job["preview"][0][1] == "Card declined"

    checked = await dry_run(client, db, org, job["id"])
    counts = checked["counts"]
    assert (counts["valid"], counts["errors"], counts["duplicates"], counts["new_customers"]) == (
        2, 1, 1, 1,
    )  # fmt: skip
    assert counts["imported"] == 0 and imported(urls, org, job["id"]) == []  # a dry run writes none
    issues: Any = expect(
        client.get(f"{API}/imports/{job['id']}/issues", headers=org.admin.headers), 200
    )
    assert [(i["row_number"], i["kind"]) for i in issues] == [(4, "error"), (5, "duplicate")]
    bad_date = '"31/31/2025" is not a date and time we understand'
    assert issues[0]["errors"] == [{"field": "created_at", "message": bad_date}]
    report = client.get(f"{API}/imports/{job['id']}/errors.csv", headers=org.admin.headers)
    assert report.status_code == 200 and report.headers["content-type"].startswith("text/csv")
    assert "'=HYPERLINK" in report.text  # formula neutralised (SECURITY_DESIGN.md §1)

    assert call(client, org, job["id"], "start")["status"] == "importing"
    assert await work(db, org, job["id"]) == "completed"
    done = detail(client, org, job["id"])
    assert done["counts"]["imported"] == 2 and done["finished_at"] is not None
    rows = imported(urls, org, job["id"])
    assert [(r[0], r[1], r[2], r[3], r[6], r[7], r[8]) for r in rows] == [
        ("OLD-1", "resolved", "critical", "import", "ann@example.com", 1, 1),
        ("OLD-2", "open", "medium", "import", "ann@example.com", 1, 1),
    ]
    assert rows[0][5].year == 2025  # historical time kept
    assert all(r[9] is None and r[10] is None for r in rows)  # no SLA, no auto-assignment
    with as_owner(urls, org.id) as conn:
        assert scalar(conn, "SELECT file_content IS NULL FROM import_jobs WHERE id = %s",
                      (job["id"],)) is True  # fmt: skip
        actions = [a for (a,) in conn.execute(
            "SELECT action FROM audit_logs WHERE entity_id = %s ORDER BY created_at, action",
            (job["id"],),
        )]  # fmt: skip
    assert set(actions) == {"import_uploaded", "import_errors_exported", "import_started",
                            "import_completed"}  # fmt: skip
    # Imported tickets are ordinary tickets: the inbox finds them by external reference text.
    listed = expect(client.get(f"{API}/tickets", params={"q": "Parcel late"},
                               headers=org.admin.headers), 200)  # fmt: skip
    assert [t["subject"] for t in listed["items"]] == ["Parcel late"]


async def test_the_same_file_twice_imports_nothing_twice(
    client: TestClient, db: Database, org: Org
) -> None:
    first = upload(client, org)
    await dry_run(client, db, org, first["id"])
    call(client, org, first["id"], "start")
    assert await work(db, org, first["id"]) == "completed"

    again = upload(client, org)
    counts = (await dry_run(client, db, org, again["id"]))["counts"]
    assert (counts["valid"], counts["duplicates"], counts["errors"]) == (0, 3, 1)
    refused = call(client, org, again["id"], "start", 409)
    assert "no rows to import" in refused["detail"]


async def test_cancel_during_import_rolls_everything_back(
    client: TestClient, db: Database, org: Org, urls: StackUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "CHUNK_ROWS", 1)
    job = upload(client, org)
    await dry_run(client, db, org, job["id"])
    call(client, org, job["id"], "start")
    real = pipeline._progress
    calls = 0

    async def cancel_after_first(*args: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # the first ticket is written (uncommitted) by now
            call(client, org, job["id"], "cancel", 200)
        await real(*args)

    monkeypatch.setattr(pipeline, "_progress", cancel_after_first)
    assert await work(db, org, job["id"]) == "cancelled"
    assert imported(urls, org, job["id"]) == []
    with as_owner(urls, org.id) as conn:
        assert scalar(conn, "SELECT count(*) FROM customers WHERE organization_id = %s "
                      "AND email = 'ann@example.com'", (org.id,)) == 0  # fmt: skip
    assert detail(client, org, job["id"])["status"] == "cancelled"


async def test_a_failure_mid_import_rolls_back_and_can_be_retried(
    client: TestClient, db: Database, org: Org, urls: StackUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "CHUNK_ROWS", 1)
    job = upload(client, org)
    await dry_run(client, db, org, job["id"])
    call(client, org, job["id"], "start")
    real = pipeline._ticket_rows
    calls = 0

    def explode_second(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("disk full")
        return real(*args)

    monkeypatch.setattr(pipeline, "_ticket_rows", explode_second)
    assert await work(db, org, job["id"]) == "failed"
    failed = detail(client, org, job["id"])
    assert failed["status"] == "failed" and "disk full" not in failed["failure_reason"]
    assert imported(urls, org, job["id"]) == []

    monkeypatch.setattr(pipeline, "_ticket_rows", real)
    await dry_run(client, db, org, job["id"])  # the file was kept
    call(client, org, job["id"], "start")
    assert await work(db, org, job["id"]) == "completed"
    assert len(imported(urls, org, job["id"])) == 2


async def test_analysis_is_queued_only_when_asked(
    client: TestClient, db: Database, org: Org
) -> None:
    job = upload(client, org)
    mapping = job["mapping"]
    saved = expect(
        client.put(f"{API}/imports/{job['id']}/mapping", headers=org.admin.headers,
                   json={"mapping": mapping, "options": {"analyse": True, "day_first": True}}),
        200,
    )  # fmt: skip
    assert saved["options"]["analyse"] is True
    await dry_run(client, db, org, job["id"])
    call(client, org, job["id"], "start")
    queue = FakeQueue()
    assert await work(db, org, job["id"], queue) == "completed"
    assert [j[0] for j in queue.jobs] == ["analyse_ticket", "analyse_ticket"]
    assert {j[3] for j in queue.jobs} == {"import"}


def test_files_refused(client: TestClient, org: Org) -> None:
    assert "text/csv" in upload(client, org, media="application/json", code=415)["detail"]
    assert "Excel" in upload(client, org, b"PK\x03\x04xx", code=422)["detail"]
    assert ".csv" in upload(client, org, filename="tickets.exe", code=422)["detail"]
    big = b"Subject\n" + b"x" * csvfile.MAX_FILE_BYTES
    assert "larger than" in upload(client, org, big, code=413)["detail"]


def test_uploads_are_rate_limited(client: TestClient, org: Org) -> None:
    for _ in range(5):
        upload(client, org)
    refused = client.post(f"{API}/imports", params={"filename": "a.csv"}, content=CSV,
                          headers=org.admin.headers | {"Content-Type": "text/csv"})  # fmt: skip
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0


async def test_state_rules(client: TestClient, db: Database, org: Org) -> None:
    job = upload(client, org)
    assert "dry run first" in call(client, org, job["id"], "start", 409)["detail"]
    incomplete = {k: v for k, v in job["mapping"].items() if k != "created_at"}
    saved = expect(client.put(f"{API}/imports/{job['id']}/mapping", headers=org.admin.headers,
                              json={"mapping": incomplete}), 200)  # fmt: skip
    assert saved["mapping_problems"] == ["created_at must be mapped."]
    assert "mapping is incomplete" in call(client, org, job["id"], "validate", 409)["detail"]
    expect(client.put(f"{API}/imports/{job['id']}/mapping", headers=org.admin.headers,
                      json={"mapping": job["mapping"]}), 200)  # fmt: skip
    await dry_run(client, db, org, job["id"])
    # A mapping change after the dry run means the dry run must be repeated.
    changed = expect(client.put(f"{API}/imports/{job['id']}/mapping", headers=org.admin.headers,
                                json={"mapping": job["mapping"],
                                      "options": {"day_first": False}}), 200)  # fmt: skip
    assert changed["status"] == "uploaded"
    call(client, org, job["id"], "cancel", 200)
    call(client, org, job["id"], "cancel", 409)

    # One import at a time per organisation.
    a, b = upload(client, org), upload(client, org)
    await dry_run(client, db, org, a["id"])
    await dry_run(client, db, org, b["id"])
    call(client, org, a["id"], "start")
    assert "Another import is running" in call(client, org, b["id"], "start", 409)["detail"]


async def test_organisations_are_separate(
    client: TestClient, db: Database, settings: Settings, urls: StackUrls
) -> None:
    tokens = AccessTokenService(settings)
    a, b = build_org(client, tokens, "imports-a"), build_org(client, tokens, "imports-b")
    for org in (a, b):  # the same file in both: nothing is a duplicate of the other's tickets
        job = upload(client, org)
        assert (await dry_run(client, db, org, job["id"]))["counts"]["valid"] == 2
        call(client, org, job["id"], "start")
        assert await work(db, org, job["id"]) == "completed"
        assert len(imported(urls, org, job["id"])) == 2
    customers = []
    for org in (a, b):  # each organisation got its own customer, never the other's
        with as_owner(urls, org.id) as conn:
            customers.append(conn.execute(
                "SELECT id FROM customers WHERE email = 'ann@example.com'").fetchall())  # fmt: skip
    assert len(customers[0]) == len(customers[1]) == 1 and customers[0] != customers[1]


async def test_stalled_jobs_are_queued_again(
    client: TestClient, db: Database, org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = upload(client, org)
    call(client, org, job["id"], "validate")  # queued nowhere (no queue in these tests)
    later = datetime.now(UTC) + jobs.STALL_AFTER + timedelta(minutes=1)
    monkeypatch.setattr(jobs, "_now", lambda: later)
    queue = FakeQueue()
    assert await jobs.sweep_imports({"db": db, "redis": queue}) >= 1
    assert ("process_import", str(org.id), job["id"], f"process_import:{job['id']}") in queue.jobs
    assert await work(db, org, job["id"]) == "ready"
    again = FakeQueue()
    await jobs.sweep_imports({"db": db, "redis": again})
    assert all(queued[2] != job["id"] for queued in again.jobs)  # ready: no longer the worker's


def test_missing_job_is_404(client: TestClient, org: Org) -> None:
    expect(client.get(f"{API}/imports/{uuid.uuid4()}", headers=org.admin.headers), 404)


# --- 100,000 rows, timed (P11 DoD: "100k-row performance check locally") -------------------
# Opt-in, because it takes over a minute and writes 100,000 tickets to the test database:
#   RESOLVEAI_IMPORT_PERF=1 infra/scripts/test-backend.sh tests/integration/test_imports.py \
#       -k 100k -s
# The bound is generous (a slow laptop must pass); the printed times are what to look at.

PERF_ROWS = int(os.environ.get("RESOLVEAI_IMPORT_PERF_ROWS", "100000"))


def big_csv() -> bytes:
    lines = ["Ticket ID,Subject,Description,Email,Status,Created,Resolved"]
    for i in range(PERF_ROWS):
        day = 1 + i % 28
        lines.append(
            f"P{i},Order {i},Late {i},c{i % 5000}@ex.io,resolved,"
            f"2025-02-{day:02d} 09:00,2025-02-{day:02d} 15:00"
        )
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.skipif(
    os.environ.get("RESOLVEAI_IMPORT_PERF") != "1", reason="set RESOLVEAI_IMPORT_PERF=1"
)
async def test_100k_rows(
    client: TestClient, db: Database, settings: Settings, urls: StackUrls
) -> None:
    org = build_org(client, AccessTokenService(settings), "imports-perf")
    content = big_csv()
    assert len(content) <= csvfile.MAX_FILE_BYTES

    started = time.perf_counter()
    job = upload(client, org, content)
    uploaded = time.perf_counter()
    call(client, org, job["id"], "validate")
    assert await work(db, org, job["id"]) == "ready"
    validated = time.perf_counter()
    assert detail(client, org, job["id"])["counts"]["valid"] == PERF_ROWS
    call(client, org, job["id"], "start")
    assert await work(db, org, job["id"]) == "completed"
    finished = time.perf_counter()

    with as_owner(urls, org.id) as conn:
        count = scalar(conn, "SELECT count(*) FROM tickets WHERE import_job_id = %s", (job["id"],))
        customers = scalar(
            conn,
            "SELECT count(*) FROM customers WHERE organization_id = %s AND email LIKE '%%@ex.io'",
            (org.id,),
        )
    assert count == PERF_ROWS and customers == min(PERF_ROWS, 5000)
    print(
        f"\n{PERF_ROWS:,} rows, {len(content) / 1e6:.1f} MB: upload {uploaded - started:.1f}s, "
        f"dry run {validated - uploaded:.1f}s, import {finished - validated:.1f}s"
    )
    assert finished - started < 600
