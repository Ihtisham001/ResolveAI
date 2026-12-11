"""The E2E import worker keeps every production worker setting except its jobs (P11-T4).

arq builds the worker from the settings class's own ``__dict__``, so a setting that is only
inherited is lost; this pins that the import worker connects to the same Redis and runs the
same startup hook as the real worker.
"""

from typing import Any, cast

from arq.worker import get_kwargs

from app.worker.settings import WorkerSettings
from tests.e2e_import_worker import ImportWorkerSettings


def test_import_worker_keeps_production_settings_except_jobs() -> None:
    production: dict[str, Any] = dict(get_kwargs(cast(Any, WorkerSettings)))
    imports_only: dict[str, Any] = dict(get_kwargs(cast(Any, ImportWorkerSettings)))

    assert imports_only.keys() == production.keys()
    for key in production.keys() - {"functions", "cron_jobs"}:
        assert imports_only[key] is production[key], key
    assert [f.name for f in imports_only["functions"]] == ["process_import"]
    assert imports_only["cron_jobs"] == []
