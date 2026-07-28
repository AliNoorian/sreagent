"""Connection health and notification-delivery worker."""

from __future__ import annotations

import asyncio
import logging
import signal

from .alerting.delivery import execute_channel
from .alerting.store import claim_delivery, finish_delivery
from .config import settings
from .connections.probes import probe_connection
from .connections.store import due_connections, record_health
from .db import postgres

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("sreagent.monitor")


async def _health_pass() -> None:
    semaphore = asyncio.Semaphore(8)

    async def check(connection) -> None:
        async with semaphore:
            result = await probe_connection(connection)
            await record_health(connection["id"], result)
            log.info(
                "connection uid=%s status=%s latency_ms=%s",
                connection["uid"],
                result.status,
                result.latency_ms,
            )

    await asyncio.gather(*(check(connection) for connection in await due_connections()))


async def _deliver_one() -> bool:
    claimed = await claim_delivery()
    if claimed is None:
        return False
    delivery = claimed["delivery"]
    result = await execute_channel(
        claimed["channel"], claimed["payload"], str(delivery["id"])
    )
    final = await finish_delivery(delivery, claimed["channel"], result)
    log.info(
        "delivery id=%s channel=%s status=%s attempt=%s",
        delivery["id"],
        claimed["channel"]["uid"],
        final,
        int(delivery["attempt"]) + 1,
    )
    return True


async def _delivery_pass(limit: int = 50, concurrency: int = 8) -> int:
    processed = 0
    while processed < limit:
        width = min(concurrency, limit - processed)
        outcomes = await asyncio.gather(
            *(_deliver_one() for _ in range(width)), return_exceptions=True
        )
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                log.error(
                    "notification delivery crashed; it will be reclaimed",
                    exc_info=(type(outcome), outcome, outcome.__traceback__),
                )
        completed = sum(outcome is True for outcome in outcomes)
        processed += completed
        if completed == 0:
            break
    return processed


async def _health_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await _health_pass()
        except Exception:
            log.exception("connection health pass failed")
        try:
            await asyncio.wait_for(
                stop.wait(), timeout=max(settings.connection_health_interval_s, 5)
            )
        except asyncio.TimeoutError:
            pass


async def _delivery_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            processed = await _delivery_pass()
        except Exception:
            log.exception("notification delivery pass failed")
            processed = 0
        delay = 0.05 if processed else max(settings.delivery_poll_interval_s, 0.05)
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


async def run() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await postgres.connect()
    try:
        await asyncio.gather(_health_loop(stop), _delivery_loop(stop))
    finally:
        await postgres.close()


if __name__ == "__main__":
    asyncio.run(run())
