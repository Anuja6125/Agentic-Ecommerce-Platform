from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.modules.watchdog.schemas import WatchdogPollRequest
from app.modules.watchdog.service import PriceRestockWatchdogService

logger = logging.getLogger(__name__)


class WatchdogBackgroundWorker:
    """Isolated local asyncio scheduler polling PostgreSQL watch rules with restart recovery."""

    def __init__(
        self,
        *,
        settings: Settings,
        db_manager: DatabaseManager,
        service: PriceRestockWatchdogService,
    ) -> None:
        self._settings = settings
        self._db_manager = db_manager
        self._service = service
        self._worker_id = f"local-watchdog-{uuid.uuid4().hex[:8]}"
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self.is_running or not self._settings.watchdog_enabled:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name=f"watchdog-loop-{self._worker_id}")
        logger.info(
            "WatchdogBackgroundWorker started (worker_id=%s, interval=%ss)",
            self._worker_id,
            self._settings.watchdog_poll_interval_seconds,
        )

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        logger.info("WatchdogBackgroundWorker stopped (worker_id=%s)", self._worker_id)

    async def restart(self) -> int:
        """Stop, recover stale leases from DB, and restart worker loop."""
        await self.stop()
        recovered = 0
        async with self._db_manager.session_factory() as session:
            recovered = await self._service.recover_stale_work(session)
        if self._settings.app_env != "test":
            await self.start()
        return recovered

    async def _loop(self) -> None:
        # On startup, recover any stale locks left from a prior process crash/restart
        try:
            async with self._db_manager.session_factory() as session:
                recovered = await self._service.recover_stale_work(session)
                if recovered > 0:
                    logger.info("Watchdog recovered %d stale rule lease(s) on startup", recovered)
        except Exception:
            logger.exception("Watchdog startup recovery check failed")

        interval = float(self._settings.watchdog_poll_interval_seconds)
        while not self._stop_event.is_set():
            try:
                async with self._db_manager.session_factory() as session:
                    await self._service.run_poll_cycle(
                        session,
                        WatchdogPollRequest(
                            worker_id=self._worker_id,
                            trigger_source="SCHEDULER",
                        ),
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Watchdog poll iteration error (will retry next interval)")

            with suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
