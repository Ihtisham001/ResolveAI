"""A worker that runs only imports, for the Playwright stack (CI's E2E job; P11-T4).

The E2E stack runs no worker, so no ticket is analysed or embedded and the other specs see a
stable "not analysed yet" state. The import wizard's spec needs the dry run and the import to
actually run, so this worker registers ``process_import`` alone, with the production settings
(same queue, same timeout) and no cron jobs. It takes other jobs off the queue too and drops
them as unknown functions; in this stack nothing would run them anyway. Never run it next to the
real worker.

    arq tests.e2e_import_worker.ImportWorkerSettings
"""

from typing import Any

from app.worker.settings import WorkerSettings


def _named(name: str) -> Any:
    return next(f for f in WorkerSettings.functions if getattr(f, "name", None) == name)


# Not a subclass: arq reads only the settings class's own ``__dict__`` (arq.worker.get_kwargs), so
# inherited settings would be silently dropped and the worker would fall back to localhost Redis.
# Copy every production setting, then narrow the jobs.
ImportWorkerSettings = type(
    "ImportWorkerSettings",
    (),
    {
        **{k: v for k, v in vars(WorkerSettings).items() if not k.startswith("__")},
        "functions": [_named("process_import")],
        "cron_jobs": [],
    },
)
