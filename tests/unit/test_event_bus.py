import asyncio
from contextlib import aclosing

from packages.platform_core.adapters.redis.event_bus import RedisRunEventBus


def test_unavailable_notifications_keep_producing_poll_ticks():
    # No listener exists at this local socket. The database remains the source of truth.
    bus = RedisRunEventBus("unix:///nonexistent/dap-event-bus.sock")

    async def probe():
        for subscription in (
            bus.subscribe_run("tenant", "run", poll_timeout=0.01),
            bus.subscribe_attention("tenant", "user", poll_timeout=0.01),
        ):
            async with aclosing(subscription) as events:
                for _ in range(2):
                    assert await asyncio.wait_for(anext(events), 1) is None

    try:
        asyncio.run(probe())
    finally:
        bus.close()
