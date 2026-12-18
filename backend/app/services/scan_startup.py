from __future__ import annotations

import asyncio
import logging

from app.config import settings
from app.services import card_db_install

logger = logging.getLogger(__name__)


async def start_scan_services() -> None:
    if settings.local_dev:
        from app.routers.watcher import get_watcher_configs
        from app.services.scan_watcher import start_watcher

        for slot, cfg in enumerate(get_watcher_configs()):
            if cfg.enabled and cfg.directory:
                try:
                    await asyncio.to_thread(
                        start_watcher,
                        slot,
                        watch_dir=cfg.directory,
                        debounce_seconds=cfg.debounce_seconds,
                        mode=cfg.mode,
                        language=cfg.language,
                        game=cfg.game,
                        move_processed=cfg.move_processed,
                        image_extensions=cfg.image_extensions,
                    )
                    logger.info("Watcher %d started, monitoring: %s", slot, cfg.directory)
                except Exception as e:
                    logger.error("Failed to start watcher %d: %s", slot, e)

    from app.services.session_ingest import resume_interrupted_jobs

    try:
        await resume_interrupted_jobs()
    except Exception:
        logger.exception("Could not resume interrupted ingest sessions")


async def warm_identifier_and_start(has_cards: bool) -> None:
    from app.services.session_ingest import register_loop

    loop = asyncio.get_running_loop()
    if not has_cards:
        register_loop(loop, reset=True)
        card_db_install.on_installed(lambda: asyncio.run_coroutine_threadsafe(start_scan_services(), loop))
        logger.info("No card database yet: scanner watchers and interrupted identification jobs wait for its install")
        return

    from app.services.identification import CardIdentifier

    await asyncio.to_thread(CardIdentifier.get_instance)
    logger.info("Identification index warmup complete")
    register_loop(loop, reset=True)
    await start_scan_services()
