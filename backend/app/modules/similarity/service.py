"""Ticket embeddings (P6-T1): embed a ticket's text with the registry's active embedder.

Runs in the worker, never in a request. Each run is one transaction bound to the ticket's
organisation (``bind_tenant``), so RLS applies exactly as for the API; every query also names the
organisation.

* **One row per ticket.** The text (subject and description) never changes after creation, so a
  ticket is embedded once per embedding model. A row from an older model is replaced (UPDATE)
  when another model is active; a row from the active model is left alone.
* **No model, no row.** If the registry has no usable embedder, nothing is stored and the sweeper
  retries once one is synced. Embedding failures raise (ARQ retries the job); there is no failure
  row because a missing vector already means "not embedded".
"""

import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.core.tenancy import bind_tenant
from app.modules.ai_triage.service import ticket_text
from app.modules.ml_models import service as registry
from app.modules.ml_models.models import MlModel
from app.modules.similarity.models import DIMENSION, TicketEmbedding
from app.modules.tickets.models import Ticket
from ml_runtime import ArtifactError, artifacts
from ml_runtime.embed import Embedder

logger = get_logger("app.similarity")

TASK = "embedding"


_SHARED: dict[tuple[str, str], Embedder] = {}
_SHARED_LOCK = threading.Lock()


def load_embedder(row: MlModel, models_dir: Path | None = None) -> Embedder:
    """The embedder for a registry row; its version and hash must be the lock's.

    One instance per version and directory in a process (P13): the API's query embedder and the
    inline jobs' embedder share it instead of holding two ~125 MiB copies. ONNX Runtime sessions
    and tokenizers may be used from several threads at once.
    """
    spec = artifacts.spec_for_version(row.version)
    if spec.task != row.task or spec.sha256[spec.model_file] != row.sha256:
        raise ArtifactError(f"{row.version}: registry row differs from the lock")
    key = (spec.version, str(models_dir))
    with _SHARED_LOCK:
        if key not in _SHARED:
            _SHARED[key] = _load(spec, models_dir)
        return _SHARED[key]


def _load(spec: artifacts.ModelSpec, models_dir: Path | None) -> Embedder:
    embedder = Embedder.from_spec(spec, models_dir)
    if embedder.info.dimension != DIMENSION:
        raise ArtifactError(
            f"{spec.version}: {embedder.info.dimension}-d, the table holds {DIMENSION}"
        )
    return embedder


@dataclass(frozen=True)
class Active:
    row: MlModel
    embedder: Embedder


class EmbedderCache:
    """The registry's active embedder, loaded once per version (like ``ai_triage.ModelCache``)."""

    def __init__(self, models_dir: Path | None = None) -> None:
        self._models_dir = models_dir
        self._loaded: Active | None = None

    async def active(self, sessionmaker: async_sessionmaker[AsyncSession]) -> Active | None:
        # ml_models is global (no organisation, no RLS) and read-only for the app role.
        async with sessionmaker() as session, session.begin():
            row = await registry.active_model(session, TASK)
        if row is None:
            return None
        if self._loaded is None or self._loaded.row.id != row.id:
            try:
                self._loaded = Active(row, load_embedder(row, self._models_dir))
            except ArtifactError as error:
                logger.warning("embedder_unavailable", error=str(error))
                return None
        return self._loaded


async def embed_ticket(
    sessionmaker: async_sessionmaker[AsyncSession],
    cache: EmbedderCache,
    organization_id: uuid.UUID,
    ticket_id: uuid.UUID,
) -> str:
    """embedded | already_embedded | ticket_not_found | model_unavailable"""
    active = await cache.active(sessionmaker)
    if active is None:
        logger.warning("embedding_waiting_for_model", ticket_id=str(ticket_id))
        return "model_unavailable"
    async with sessionmaker() as session:
        bind_tenant(session, organization_id)
        async with session.begin():
            ticket = (
                await session.execute(
                    select(Ticket).where(
                        Ticket.organization_id == organization_id, Ticket.id == ticket_id
                    )
                )
            ).scalar_one_or_none()
            if ticket is None:
                return "ticket_not_found"
            current = await session.scalar(
                select(TicketEmbedding.model_id).where(
                    TicketEmbedding.organization_id == organization_id,
                    TicketEmbedding.ticket_id == ticket_id,
                )
            )
            if current == active.row.id:
                return "already_embedded"
            (vector,) = active.embedder.embed([ticket_text(ticket)])
            values = [float(x) for x in vector]
            statement = insert(TicketEmbedding).values(
                ticket_id=ticket_id,
                organization_id=organization_id,
                model_id=active.row.id,
                embedding=values,
            )
            # Two runs at once (job and sweep): the later one replaces only an older model's row.
            statement = statement.on_conflict_do_update(
                index_elements=[TicketEmbedding.ticket_id],
                set_={
                    "model_id": statement.excluded.model_id,
                    "embedding": statement.excluded.embedding,
                },
                where=TicketEmbedding.model_id != statement.excluded.model_id,
            )
            await session.execute(statement)
            logger.info("ticket_embedded", ticket_id=str(ticket_id), model=active.row.version)
            return "embedded"
