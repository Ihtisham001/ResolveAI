"""A worker that runs only imports, for the Playwright stack (CI's E2E job; P11-T4).

The E2E stack runs no worker, so no ticket is analysed or embedded and the other specs see a
stable "not analysed yet" state. The import wizard's spec needs the dry run and the import to
actually run, so this worker registers ``process_import`` alone, with the production settings
(same queue, same timeout) and no cron jobs. It takes other jobs off the queue too and drops
them as unknown functions; in this stack nothing would run them anyway. Never run it next to the
real worker.

    arq tests.e2e_import_worker.ImportWorkerSettings
"""

from typing import Any, ClassVar

from app.worker.settings import WorkerSettings


def _named(name: str) -> Any:
    return next(f for f in WorkerSettings.functions if getattr(f, "name", None) == name)


class ImportWorkerSettings(WorkerSettings):
    functions: ClassVar[list[Any]] = [_named("process_import")]
    cron_jobs: ClassVar[list[Any]] = []
