"""100,000-row import, timed (P11 DoD: "100k-row performance check locally").

Opt-in, because it takes about a minute and writes 100,000 tickets to the test database:

    RESOLVEAI_IMPORT_PERF=1 infra/scripts/test-backend.sh tests/integration/test_imports_perf.py -s

The floors are generous (a slow laptop must pass); the printed times are what to look at.
"""

import os
import time

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import Database
from app.modules.auth.tokens import AccessTokenService
from app.modules.imports import csvfile
from tests.integration.conftest import StackUrls
from tests.integration.identity import as_owner, scalar
from tests.integration.security.world import build_org
from tests.integration.test_imports import (  # noqa: F401  (fixtures)
    anyio_backend,
    call,
    client,
    db,
    detail,
    settings,
    upload,
    work,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.environ.get("RESOLVEAI_IMPORT_PERF") != "1", reason="set RESOLVEAI_IMPORT_PERF=1"
    ),
]
ROWS = int(os.environ.get("RESOLVEAI_IMPORT_PERF_ROWS", "100000"))


def big_csv() -> bytes:
    lines = ["Ticket ID,Subject,Description,Email,Status,Created,Resolved"]
    for i in range(ROWS):
        day = 1 + i % 28
        lines.append(
            f"P{i},Order {i},Late {i},c{i % 5000}@ex.io,resolved,"
            f"2025-02-{day:02d} 09:00,2025-02-{day:02d} 15:00"
        )
    return ("\n".join(lines) + "\n").encode()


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
    assert detail(client, org, job["id"])["counts"]["valid"] == ROWS
    call(client, org, job["id"], "start")
    assert await work(db, org, job["id"]) == "completed"
    imported = time.perf_counter()

    with as_owner(urls, org.id) as conn:
        count = scalar(conn, "SELECT count(*) FROM tickets WHERE import_job_id = %s", (job["id"],))
        customers = scalar(conn, "SELECT count(*) FROM customers WHERE organization_id = %s "
                           "AND email LIKE '%%@ex.io'", (org.id,))  # fmt: skip
    assert count == ROWS and customers == min(ROWS, 5000)
    print(
        f"\n{ROWS:,} rows, {len(content) / 1e6:.1f} MB: upload {uploaded - started:.1f}s, "
        f"dry run {validated - uploaded:.1f}s, import {imported - validated:.1f}s"
    )
    assert imported - started < 600
