"""Operator commands for the model registry (owner role, like migrations).

    python -m app.modules.ml_models list
    python -m app.modules.ml_models sync [--models-dir DIR] [--skip-missing]   # after fetch
    python -m app.modules.ml_models activate VERSION

Needs RESOLVEAI_MIGRATION_DATABASE_URL. Each command is one transaction.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_migration_engine
from app.modules.ml_models.models import MlModel
from app.modules.ml_models.service import RegistryError, activate, sync
from ml_runtime import ArtifactError


async def run(args: argparse.Namespace) -> int:
    secret = get_settings().migration_database_url
    if secret is None:
        print("RESOLVEAI_MIGRATION_DATABASE_URL is not set (owner role)", file=sys.stderr)
        return 1
    engine = create_migration_engine(secret.get_secret_value())
    try:
        async with AsyncSession(engine) as session, session.begin():
            if args.command == "sync":
                changes = await sync(session, args.models_dir, skip_missing=args.skip_missing)
                print("\n".join(changes) or "registry already matches models.lock.json")
            elif args.command == "activate":
                row = await activate(session, args.version)
                print(f"active {row.task} model: {row.version}")
            rows = await session.scalars(select(MlModel).order_by(MlModel.task, MlModel.created_at))
            for row in rows:
                mark = "*" if row.is_active else " "
                print(f"{mark} {row.task:<15} {row.version}  {row.created_at:%Y-%m-%d %H:%M}")
    except (RegistryError, ArtifactError) as error:
        print(f"not changed: {error}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.modules.ml_models")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show registered versions (* = active)")
    sync_cmd = commands.add_parser("sync", help="register the versions in models.lock.json")
    sync_cmd.add_argument("--models-dir", type=Path, default=None)
    sync_cmd.add_argument(
        "--skip-missing", action="store_true", help="skip versions whose files are not fetched"
    )
    activate_cmd = commands.add_parser("activate", help="make a version its task's active model")
    activate_cmd.add_argument("version")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
