"""The import pipeline the worker runs (P11-T2, P11-T3; FR-10.3 to FR-10.8).

Both runs stream the stored file in chunks of ``CHUNK_ROWS`` rows, in a session bound to the
job's organisation (RLS applies), and check between chunks that the job was not cancelled.

**Dry run** (``validate``): cleans and validates every row, checks duplicates within the file and
against the organisation's tickets, and works out which customers would be created. It writes
nothing but the job's counters and row issues (at most ``MAX_STORED_ROW_ISSUES``), committed per
chunk so the page shows progress. It ends ``ready``.

**Import** (``import``), only after a dry run of the current mapping:

* **All or nothing** (D-P11T3-2): every ticket, customer, message and event is written in one
  transaction, committed together with the job's ``completed`` status. A cancellation, a crash or
  any error rolls the whole import back; nothing half-imported is ever visible. Progress counters
  go through a second session that commits on its own.
* **Idempotent**: the rows are validated and checked for duplicates again inside the
  transaction, under a per-organisation advisory lock, so a re-run or a second upload of the same
  file imports nothing twice (external id and content hash, FR-10.5).
* **Ticket numbers** are taken a chunk at a time in short transactions of their own, so the
  organisation's sequence row is never locked for the length of an import (portal tickets keep
  being created meanwhile). A rolled-back import leaves a gap in the numbers, never a duplicate.
* Imported tickets keep their historical times, have ``source = 'import'`` and
  ``import_job_id``, a first customer message (the description) and a ``created`` event by the
  system. They get **no SLA due times** and are not auto-assigned (D-P11T3-3): historical tickets
  would otherwise raise a flood of breach alerts and assignments. Embeddings follow from the
  existing backfill sweep; classification and sentiment are queued only when the import asks for
  it (``options.analyse``, FR-10.8), because the analysis sweep only looks at recent tickets.
"""

import hashlib
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import islice
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.audit.recorder import record_audit
from app.modules.customers.models import Customer
from app.modules.imports import csvfile
from app.modules.imports.csvfile import ImportFileError
from app.modules.imports.models import (
    CANCELLED,
    COMPLETED,
    FAILED,
    IMPORTING,
    READY,
    VALIDATING,
    ImportJob,
    ImportRowError,
)
from app.modules.imports.rows import CleanRow, Issue, RowContext, clean_row, raw_values
from app.modules.organizations.models import Organization
from app.modules.tickets import state_machine as sm
from app.modules.tickets.defaults import format_reference
from app.modules.tickets.models import (
    Ticket,
    TicketCategory,
    TicketEvent,
    TicketMessage,
    TicketSequence,
)
from app.modules.users.models import Role, User
from app.modules.users.repository import STAFF_ROLES

logger = get_logger(__name__)

CHUNK_ROWS: Final = 500
MAX_STORED_ROW_ISSUES: Final = 5_000
GENERIC_FAILURE: Final = (
    "The import failed unexpectedly. Run the dry run again, or contact support."
)
# Two imports of one organisation never check duplicates at the same time.
_LOCK_NAMESPACE: Final = 0x1A7  # arbitrary, documented in DATABASE_DESIGN.md §3.4


class JobCancelledError(Exception):
    """The job's status changed under the worker (cancelled by an admin)."""


@dataclass
class Counters:
    processed: int = 0
    valid: int = 0
    duplicates: int = 0
    errors: int = 0
    imported: int = 0
    new_customers: int = 0
    stored_issues: int = 0


@dataclass
class CustomerResolver:
    """Finds each row's customer: by external id first, then email; new ones are remembered so
    a customer appearing in several rows is created once."""

    session: AsyncSession
    organization_id: uuid.UUID
    by_ref: dict[str, uuid.UUID | None] = field(default_factory=dict)
    by_email: dict[str, tuple[uuid.UUID, str | None] | None] = field(default_factory=dict)
    new: dict[str, uuid.UUID] = field(default_factory=dict)  # "ref:x" / "email:y" -> new id

    async def load(self, rows: Sequence[CleanRow]) -> None:
        refs = {
            r.customer_ref for r in rows if r.customer_ref and r.customer_ref not in self.by_ref
        }
        emails = {
            r.customer_email
            for r in rows
            if r.customer_email and r.customer_email not in self.by_email
        }
        if refs:
            by_ref = await self.session.execute(
                select(Customer.external_ref, Customer.id).where(
                    Customer.organization_id == self.organization_id,
                    Customer.external_ref.in_(refs),
                )
            )
            known = {ref: cid for ref, cid in by_ref.all()}
            self.by_ref.update({ref: known.get(ref) for ref in refs})
        if emails:
            by_email = await self.session.execute(
                select(func.lower(Customer.email), Customer.id, Customer.external_ref).where(
                    Customer.organization_id == self.organization_id,
                    Customer.email.in_(emails),
                )
            )
            known_e = {email: (cid, ref) for email, cid, ref in by_email.all()}
            self.by_email.update({email: known_e.get(email) for email in emails})

    def resolve(self, row: CleanRow) -> tuple[uuid.UUID | None, Issue | None, bool]:
        """``(existing or new customer id, issue, created now)``; call ``load`` first."""
        if row.customer_ref:
            existing = self.by_ref.get(row.customer_ref)
            if existing is not None:
                return existing, None, False
        if row.customer_email:
            match = self.by_email.get(row.customer_email)
            if match is not None:
                cid, ref = match
                if row.customer_ref and ref and ref != row.customer_ref:
                    return None, Issue(
                        "customer_email",
                        "belongs to a customer with another customer ID",
                    ), False  # fmt: skip
                return cid, None, False
        keys = [f"ref:{row.customer_ref}"] if row.customer_ref else []
        keys += [f"email:{row.customer_email}"] if row.customer_email else []
        for key in keys:
            if key in self.new:
                return self.new[key], None, False
        new_id = uuid7()
        for key in keys:
            self.new[key] = new_id
        return new_id, None, True


@dataclass
class Deduplicator:
    """Duplicates within the file (first occurrence wins) and against existing tickets."""

    session: AsyncSession
    organization_id: uuid.UUID
    refs: dict[str, int] = field(default_factory=dict)
    hashes: dict[bytes, int] = field(default_factory=dict)

    async def split(
        self, rows: Sequence[CleanRow]
    ) -> tuple[list[CleanRow], list[tuple[CleanRow, Issue]]]:
        refs = [r.external_ref for r in rows if r.external_ref]
        existing_refs: set[str] = set()
        if refs:
            existing_refs = set(
                await self.session.scalars(
                    select(Ticket.external_ref).where(
                        Ticket.organization_id == self.organization_id,
                        Ticket.external_ref.in_(refs),
                    )
                )
            )
        existing_hashes = set(
            await self.session.scalars(
                select(Ticket.content_hash).where(
                    Ticket.organization_id == self.organization_id,
                    Ticket.content_hash.in_([r.content_hash for r in rows]),
                )
            )
        )
        fresh: list[CleanRow] = []
        duplicates: list[tuple[CleanRow, Issue]] = []
        for row in rows:
            issue: Issue | None = None
            if row.external_ref and row.external_ref in existing_refs:
                issue = Issue("external_id", "a ticket with this ID was already imported")
            elif row.content_hash in existing_hashes:
                issue = Issue("row", "the same ticket already exists")
            elif row.external_ref and row.external_ref in self.refs:
                issue = Issue("external_id", f"repeats row {self.refs[row.external_ref]}")
            elif row.content_hash in self.hashes:
                issue = Issue("row", f"repeats row {self.hashes[row.content_hash]}")
            if issue is not None:
                duplicates.append((row, issue))
                continue
            if row.external_ref:
                self.refs[row.external_ref] = row.row_number
            self.hashes[row.content_hash] = row.row_number
            fresh.append(row)
        return fresh, duplicates


async def _insert_many(session: AsyncSession, model: type[Any], rows: list[dict[str, Any]]) -> None:
    """One multi-row ``INSERT ... VALUES`` (keys are column names; every row has the same keys).

    A chunk of ``CHUNK_ROWS`` rows stays far below PostgreSQL's 65,535 parameters; one statement
    per table and chunk instead of one per row (measured about 4 times faster)."""
    if rows:
        await session.execute(insert(model.__table__).values(rows))


async def load_context(
    session: AsyncSession, organization_id: uuid.UUID, now: datetime, *, day_first: bool
) -> RowContext:
    timezone = await session.scalar(
        select(Organization.timezone).where(Organization.id == organization_id)
    )
    categories: dict[str, uuid.UUID] = {}
    for cid, key, name in await session.execute(
        select(TicketCategory.id, TicketCategory.key, TicketCategory.name).where(
            TicketCategory.organization_id == organization_id
        )
    ):
        categories.setdefault(name.casefold(), cid)
        categories.setdefault(key.casefold(), cid)
    staff = {
        email.casefold(): uid
        for uid, email in await session.execute(
            select(User.id, User.email)
            .join(User.role)
            .where(User.organization_id == organization_id, Role.key.in_(STAFF_ROLES))
        )
    }
    return RowContext(
        timezone=ZoneInfo(timezone or "UTC"),
        now=now,
        day_first=day_first,
        categories=categories,
        staff=staff,
    )


def _chunks(
    job: ImportJob, context: RowContext
) -> Iterator[list[tuple[int, list[str], CleanRow | list[Issue]]]]:
    if job.file_content is None:  # completed or cancelled jobs only (a database check)
        raise ImportFileError("The file of this import is no longer stored.")
    text_content = csvfile.read_text(job.file_content, job.encoding)
    rows = (
        (number, values, clean_row(number, values, job.headers, job.column_mapping, context))
        for number, values in csvfile.iter_rows(text_content, job.delimiter)
    )
    while chunk := list(islice(rows, CHUNK_ROWS)):
        yield chunk


async def current_status(
    sessionmaker: async_sessionmaker[AsyncSession], organization_id: uuid.UUID, job_id: uuid.UUID
) -> str | None:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        return await session.scalar(select(ImportJob.status).where(ImportJob.id == job_id))


def _counter_values(counters: Counters) -> dict[str, int]:
    return {
        "processed_rows": counters.processed,
        "valid_rows": counters.valid,
        "duplicate_rows": counters.duplicates,
        "error_rows": counters.errors,
        "imported_rows": counters.imported,
        "created_customers": counters.new_customers,
    }


async def _issues(
    session: AsyncSession,
    job: ImportJob,
    counters: Counters,
    issues: Sequence[tuple[int, list[str], str, list[Issue]]],
) -> None:
    room = MAX_STORED_ROW_ISSUES - counters.stored_issues
    batch = [
        {
            "id": uuid7(),
            "organization_id": job.organization_id,
            "import_job_id": job.id,
            "row_number": number,
            "kind": kind,
            "errors": [issue.as_dict() for issue in found],
            "raw_row": raw_values(job.headers, values),
        }
        for number, values, kind, found in issues[: max(room, 0)]
    ]
    if batch:
        await _insert_many(session, ImportRowError, batch)
        counters.stored_issues += len(batch)


async def _classify(
    chunk: list[tuple[int, list[str], CleanRow | list[Issue]]],
    dedup: Deduplicator,
    customers: CustomerResolver,
    counters: Counters,
) -> tuple[list[tuple[CleanRow, uuid.UUID, bool]], list[tuple[int, list[str], str, list[Issue]]]]:
    """Valid, new rows with their customer, and the rows to report, for one chunk."""
    values_of = {number: values for number, values, _ in chunk}
    issues: list[tuple[int, list[str], str, list[Issue]]] = []
    clean: list[CleanRow] = []
    for number, values, result in chunk:
        if isinstance(result, CleanRow):
            clean.append(result)
        else:
            issues.append((number, values, "error", result))
    accepted: list[tuple[CleanRow, uuid.UUID, bool]] = []
    if clean:
        fresh, duplicates = await dedup.split(clean)
        for row, issue in duplicates:
            issues.append((row.row_number, values_of[row.row_number], "duplicate", [issue]))
        await customers.load(fresh)
        for row in fresh:
            customer_id, problem, created = customers.resolve(row)
            if problem is not None or customer_id is None:
                found = [problem] if problem else []
                issues.append((row.row_number, values_of[row.row_number], "error", found))
                continue
            accepted.append((row, customer_id, created))
    issues.sort(key=lambda item: item[0])
    counters.processed += len(chunk)
    counters.valid += len(accepted)
    counters.duplicates += sum(1 for item in issues if item[2] == "duplicate")
    counters.errors += sum(1 for item in issues if item[2] == "error")
    counters.new_customers += sum(1 for _, _, created in accepted if created)
    return accepted, issues


async def _job(session: AsyncSession, job_id: uuid.UUID, *, lock: bool = False) -> ImportJob | None:
    query = select(ImportJob).where(ImportJob.id == job_id)
    if lock:
        query = query.with_for_update()
    return await session.scalar(query)


async def validate(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    clock: Callable[[], datetime],
) -> str:
    """The dry run; returns the job's final status."""
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        job = await _job(session, job_id)
        if job is None or job.status != VALIDATING:
            return job.status if job else "missing"
        await session.execute(delete(ImportRowError).where(ImportRowError.import_job_id == job.id))
        context = await load_context(
            session, organization_id, clock(), day_first=bool(job.options.get("day_first"))
        )
        counters = Counters()
        dedup = Deduplicator(session, organization_id)
        customers = CustomerResolver(session, organization_id)
        try:
            for chunk in _chunks(job, context):
                _, issues = await _classify(chunk, dedup, customers, counters)
                await _issues(session, job, counters, issues)
                changed = await session.execute(
                    update(ImportJob)
                    .where(ImportJob.id == job.id, ImportJob.status == VALIDATING)
                    .values(**_counter_values(counters))
                )
                if changed.rowcount != 1:  # type: ignore[attr-defined]
                    raise JobCancelledError
                await session.commit()
        except JobCancelledError:
            await session.rollback()
            return CANCELLED
        except ImportFileError as error:
            await session.rollback()
            await fail(sessionmaker, organization_id, job_id, VALIDATING, str(error))
            return FAILED
        done = await session.execute(
            update(ImportJob)
            .where(ImportJob.id == job.id, ImportJob.status == VALIDATING)
            .values(status=READY, validated_at=clock(), failure_reason=None)
        )
        await session.commit()
        return READY if done.rowcount == 1 else CANCELLED  # type: ignore[attr-defined]


async def fail(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    expected: str,
    reason: str,
) -> None:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        await session.execute(
            update(ImportJob)
            .where(ImportJob.id == job_id, ImportJob.status == expected)
            .values(status=FAILED, failure_reason=reason[:500], finished_at=datetime.now(UTC))
        )
        await session.commit()


async def _reserve_numbers(
    sessionmaker: async_sessionmaker[AsyncSession], organization_id: uuid.UUID, count: int
) -> list[str]:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        prefix, first = (
            await session.execute(
                update(TicketSequence)
                .where(TicketSequence.organization_id == organization_id)
                .values(next_value=TicketSequence.next_value + count)
                .returning(TicketSequence.prefix, TicketSequence.next_value - count)
            )
        ).one()
        await session.commit()
    return [format_reference(prefix, first + i) for i in range(count)]


def _ticket_rows(
    job: ImportJob,
    accepted: Sequence[tuple[CleanRow, uuid.UUID, bool]],
    references: Sequence[str],
    actor: uuid.UUID | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    customers: list[dict[str, Any]] = []
    tickets: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    org = job.organization_id
    for (row, customer_id, created), reference in zip(accepted, references, strict=True):
        if created:
            customers.append(
                {
                    "id": customer_id,
                    "organization_id": org,
                    "email": row.customer_email,
                    "full_name": row.customer_name,
                    "external_ref": row.customer_ref,
                    "created_at": row.created_at,
                    "updated_at": row.created_at,
                }
            )
        ticket_id = uuid7()
        resolved = row.resolved_at if row.status in (sm.RESOLVED, sm.CLOSED) else None
        last = max(t for t in (row.created_at, row.first_response_at, resolved, row.closed_at) if t)
        tickets.append(
            {
                "id": ticket_id,
                "organization_id": org,
                "reference": reference,
                "customer_id": customer_id,
                "subject": row.subject,
                "description": row.description,
                "status": row.status,
                "priority": row.priority,
                "priority_source": "agent" if "priority" in job.column_mapping else "default",
                "category_id": row.category_id,
                "category_source": "import" if row.category_id else None,
                "assignee_id": row.assignee_id,
                "first_response_at": row.first_response_at,
                "first_resolved_at": resolved,
                "resolved_at": resolved,
                "closed_at": row.closed_at,
                "escalated": row.status == sm.ESCALATED,
                "source": "import",
                "external_ref": row.external_ref,
                "content_hash": row.content_hash,
                "import_job_id": job.id,
                "created_at": row.created_at,
                "updated_at": last,
            }
        )
        messages.append(
            {
                "id": uuid7(),
                "organization_id": org,
                "ticket_id": ticket_id,
                "author_user_id": None,
                "author_type": "customer",
                "visibility": "public",
                "body": row.description,
                "created_at": row.created_at,
            }
        )
        events.append(
            {
                "id": uuid7(),
                "organization_id": org,
                "ticket_id": ticket_id,
                "actor_user_id": actor,
                "actor_type": "system",
                "event_type": "created",
                "from_value": None,
                "to_value": {
                    "status": row.status,
                    "priority": row.priority,
                    "category_id": str(row.category_id) if row.category_id else None,
                },
                "metadata": {"source": "import", "import_job_id": str(job.id)},
                "created_at": row.created_at,
            }
        )
    return customers, tickets, messages, events


@dataclass(frozen=True)
class ImportResult:
    status: str
    ticket_ids: list[uuid.UUID]


async def run_import(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    clock: Callable[[], datetime],
) -> ImportResult:
    """The import itself; returns the final status and the new tickets' ids."""
    ticket_ids: list[uuid.UUID] = []
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        job = await _job(session, job_id)
        if job is None or job.status != IMPORTING:
            return ImportResult(job.status if job else "missing", [])
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:namespace, hashtext(:org))"),
            {"namespace": _LOCK_NAMESPACE, "org": str(organization_id)},
        )
        # Repeated statements (the duplicate lookups, and the foreign-key checks of every message
        # and event against tickets) get cached generic plans built from statistics that cannot
        # see this transaction's own rows; such a plan filtered all of the organisation's tickets
        # per row, so each chunk got slower (20,000 rows: 54 s, the last chunks 8x the first).
        # Custom plans use the parameters' unique indexes: 16 s, flat per chunk.
        await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
        actor = uuid.UUID(job.options["started_by"]) if job.options.get("started_by") else None
        context = await load_context(
            session, organization_id, clock(), day_first=bool(job.options.get("day_first"))
        )
        counters = Counters()
        dedup = Deduplicator(session, organization_id)
        customers = CustomerResolver(session, organization_id)
        try:
            for chunk in _chunks(job, context):
                accepted, _ = await _classify(chunk, dedup, customers, counters)
                if accepted:
                    references = await _reserve_numbers(
                        sessionmaker, organization_id, len(accepted)
                    )
                    new_customers, tickets, messages, events = _ticket_rows(
                        job, accepted, references, actor
                    )
                    if new_customers:
                        await _insert_many(session, Customer, new_customers)
                    await _insert_many(session, Ticket, tickets)
                    await _insert_many(session, TicketMessage, messages)
                    await _insert_many(session, TicketEvent, events)
                    ticket_ids.extend(t["id"] for t in tickets)
                    counters.imported += len(tickets)
                await _progress(sessionmaker, organization_id, job_id, counters)
            done = await session.execute(
                update(ImportJob)
                .where(ImportJob.id == job_id, ImportJob.status == IMPORTING)
                .values(
                    status=COMPLETED,
                    finished_at=clock(),
                    file_content=None,
                    failure_reason=None,
                    **_counter_values(counters),
                )
            )
            if done.rowcount != 1:  # type: ignore[attr-defined]
                raise JobCancelledError
            record_audit(
                session,
                organization_id=organization_id,
                actor_user_id=actor,
                action="import_completed",
                entity_type="import_job",
                entity_id=job_id,
                client_ip=None,
                now=clock(),
                imported_rows=counters.imported,
                duplicate_rows=counters.duplicates,
                error_rows=counters.errors,
                created_customers=counters.new_customers,
            )
            await session.commit()
        except JobCancelledError:
            await session.rollback()
            return ImportResult(CANCELLED, [])
        except ImportFileError as error:
            await session.rollback()
            await fail(sessionmaker, organization_id, job_id, IMPORTING, str(error))
            return ImportResult(FAILED, [])
    return ImportResult(COMPLETED, ticket_ids)


async def _progress(
    sessionmaker: async_sessionmaker[AsyncSession],
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    counters: Counters,
) -> None:
    """Publish the counters in their own transaction.

    ``JobCancelledError`` if the job is no longer ``importing``."""
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        changed = await session.execute(
            update(ImportJob)
            .where(ImportJob.id == job_id, ImportJob.status == IMPORTING)
            .values(**_counter_values(counters))
        )
        await session.commit()
    if changed.rowcount != 1:  # type: ignore[attr-defined]
        raise JobCancelledError


async def wants_analysis(
    sessionmaker: async_sessionmaker[AsyncSession], organization_id: uuid.UUID, job_id: uuid.UUID
) -> bool:
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        options = await session.scalar(select(ImportJob.options).where(ImportJob.id == job_id))
    return bool(options and options.get("analyse"))


def file_digest(content: bytes) -> bytes:
    return hashlib.sha256(content).digest()
