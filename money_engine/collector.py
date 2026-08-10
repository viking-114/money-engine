from __future__ import annotations

import asyncio
import logging
import signal

from money_engine.config import Settings
from money_engine.scanner import run_scan
from money_engine.shadow_engine import ShadowEngine
from money_engine.storage import Repository
from money_engine.storage.repository import save_json


async def collect(settings:Settings,once:bool=False)->int:
    repo=Repository(settings.storage.sqlite_path);repo.initialize();shadow=ShadowEngine(repo,settings);stop=asyncio.Event();log=logging.getLogger("money_engine.collector")
    try:
        loop=asyncio.get_running_loop()
        for sig in (signal.SIGINT,signal.SIGTERM):
            try:loop.add_signal_handler(sig,stop.set)
            except (NotImplementedError,RuntimeError):pass
        count=0
        while not stop.is_set():
            try:
                result=await run_scan(settings);repo.save(result);save_json(result,settings.storage.json_output_dir);summary=shadow.process(result);repo.prune(settings.collector.retention_days);count+=1
                log.info("collector_cycle_complete",extra={"market_count":len(result.observations),"shadow_summary":str(summary)})
            except Exception as exc:log.exception("collector_cycle_failed",extra={"error":str(exc)})
            if once:break
            try:await asyncio.wait_for(stop.wait(),timeout=settings.collector.interval_seconds)
            except TimeoutError:pass
        return count
    finally:log.info("collector_stopped")
