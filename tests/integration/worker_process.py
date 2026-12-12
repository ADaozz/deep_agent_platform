import asyncio
import multiprocessing
import uuid
from contextlib import contextmanager

from apps.agent_worker.main import serve
from apps.api.settings import PlatformSettings


def _run(settings, factory):
    asyncio.run(serve(settings, factory))


@contextmanager
def isolated_worker(factory, settings=None):
    settings = settings or PlatformSettings(agent_queue="verify-" + uuid.uuid4().hex)
    process = multiprocessing.get_context("spawn").Process(target=_run, args=(settings, factory))
    process.start()
    try:
        yield settings
        assert process.is_alive()
    finally:
        process.terminate()
        process.join(10)
