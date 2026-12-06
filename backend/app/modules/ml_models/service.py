"""Model registry operations (P5-T7).

Reading (``active_model``, ``load_predictor``) runs as the app role and needs no organisation:
``ml_models`` is global. Writing (``sync``, ``activate``) is an operator action through
``python -m app.modules.ml_models`` with the owner role, never through the API: the registry is
shared by every organisation, so no organisation's admin may switch it.

Only versions in ``ml_runtime/models.lock.json`` can be registered or loaded; the lock carries
their file hashes and the reported evaluation numbers, copied into ``metrics``. A row whose hash
differs from the lock is refused rather than overwritten.
"""

from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ml_models.models import MlModel
from ml_runtime import Classifier, Sentiment, artifacts

PREDICTORS: dict[str, type[Classifier] | type[Sentiment]] = {
    "classification": Classifier,
    "sentiment": Sentiment,
}
# What metadata.json says about how a model was built (the rest is in the artifact itself).
TRAINING_CONFIG_KEYS = (
    "config",
    "config_name",
    "params",
    "seed",
    "regime",
    "calibrated",
    "training_sources",
    "preprocess_version",
    "input",
    "code",
    "environment",
    "created_at",
)


class RegistryError(ValueError):
    """A registry change that would not match the lock or the stored rows."""


def _row_values(spec: artifacts.ModelSpec, metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "task": spec.task,
        "name": spec.name,
        "version": spec.version,
        "artifact_uri": spec.url[spec.model_file],
        "sha256": spec.sha256[spec.model_file],
        "metrics": spec.metrics,
        "dataset_ref": spec.dataset_ref,
        # A pretrained model used as published (the embedder) records how it is used instead.
        "training_config": (
            {k: metadata[k] for k in TRAINING_CONFIG_KEYS if k in metadata}
            if spec.trained_here
            else spec.config
        ),
    }


async def _find(session: AsyncSession, version: str) -> MlModel | None:
    result = await session.scalars(select(MlModel).where(MlModel.version == version))
    return result.one_or_none()


async def active_model(session: AsyncSession, task: str) -> MlModel | None:
    result = await session.scalars(
        select(MlModel).where(MlModel.task == task, MlModel.is_active.is_(True))
    )
    return result.one_or_none()


async def sync(
    session: AsyncSession, models_dir: Path | None = None, *, skip_missing: bool = False
) -> list[str]:
    """Register every locked version not yet registered; activate one where a task has none.

    Reads each version's metadata.json (or, for a pretrained model, hashes its files) from the
    models directory (sha256 checked), so run
    ``python -m ml_runtime.fetch`` first. With ``skip_missing`` a version whose files were not
    fetched is skipped instead of refused (the Compose ``migrate`` service; a file that is
    present but altered is still refused). Returns what changed.
    """
    models_dir = models_dir or artifacts.default_models_dir()
    changes: list[str] = []
    for spec in artifacts.read_lock():
        existing = await _find(session, spec.version)
        if existing is not None:
            if existing.sha256 != spec.sha256[spec.model_file] or existing.task != spec.task:
                raise RegistryError(f"{spec.version}: registered row differs from the lock")
            continue
        if skip_missing and not all((models_dir / spec.version / f).is_file() for f in spec.files):
            changes.append(f"skipped {spec.task} {spec.version} (not fetched)")
            continue
        metadata = artifacts.check_files(spec, models_dir)
        session.add(MlModel(**_row_values(spec, metadata)))
        changes.append(f"registered {spec.task} {spec.version}")
    await session.flush()
    for spec in artifacts.read_lock():
        if await active_model(session, spec.task) is None and await _find(session, spec.version):
            await activate(session, spec.version)
            changes.append(f"activated {spec.task} {spec.version}")
    return changes


async def activate(session: AsyncSession, version: str) -> MlModel:
    """Make ``version`` the active model of its task, in the caller's transaction."""
    try:
        spec = artifacts.spec_for_version(version)
    except artifacts.ArtifactError as error:
        raise RegistryError(str(error)) from error
    row = await _find(session, version)
    if row is None:
        raise RegistryError(f"{version} is not registered; run `sync` first")
    if row.sha256 != spec.sha256[spec.model_file]:
        raise RegistryError(f"{version}: registered row differs from the lock")
    # Deactivate first: the one-active-per-task index is checked after each statement.
    await session.execute(
        update(MlModel)
        .where(MlModel.task == row.task, MlModel.is_active.is_(True), MlModel.id != row.id)
        .values(is_active=False)
    )
    await session.execute(update(MlModel).where(MlModel.id == row.id).values(is_active=True))
    await session.refresh(row)
    return row


def load_predictor(row: MlModel, models_dir: Path | None = None) -> Classifier | Sentiment:
    """The predictor for a registry row; its version and hash must be the lock's."""
    if row.task not in PREDICTORS:
        raise artifacts.ArtifactError(f"no runtime predictor for task {row.task}")
    spec = artifacts.spec_for_version(row.version)
    if spec.task != row.task or spec.sha256[spec.model_file] != row.sha256:
        raise artifacts.ArtifactError(f"{row.version}: registry row differs from the lock")
    predictor: Classifier | Sentiment = PREDICTORS[row.task].from_spec(spec, models_dir)
    return predictor
