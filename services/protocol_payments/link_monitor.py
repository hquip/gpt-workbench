from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import threading

from .store import get_store
from .link_probe import fetch_instructions

logger = logging.getLogger(__name__)


def check_one(store, claim, *, fetch=fetch_instructions):
    try:
        pool = list(dict.fromkeys([claim.get("proxy"), *claim.get("proxy_pool", [])]))
        result = {"ok": False, "error": "monitor_proxy_missing"}
        for proxy in [p for p in pool if p][:2]:
            result = fetch(claim["url"], proxy)
            if result.get("ok"):
                claim["resolved_proxy"] = proxy
                break
            if result.get("error") not in {"transport_unavailable", "monitor_timeout", "http_502", "http_503", "http_504"}:
                break
        store.update_link(claim, result)
    except Exception:
        # Persist a fixed error code; requests and proxy exceptions can contain
        # the authenticated proxy URL or the private instructions URL.
        store.update_link(claim, {"ok": False, "error": "monitor_unavailable"})


class LinkMonitor:
    def __init__(self, store_factory=get_store):
        self.store_factory = store_factory
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="upi-link-monitor", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)

    def _loop(self):
        store = self.store_factory()
        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="upi-link-probe")
        pending = set()
        backfilled = False
        try:
            while not self.stop_event.is_set():
                try:
                    if not backfilled:
                        store.backfill_links()
                        backfilled = True
                    pending = {future for future in pending if not future.done()}
                    if len(pending) < 2:
                        for claim in store.claim_links(limit=2-len(pending)):
                            pending.add(pool.submit(check_one, store, claim))
                except Exception:
                    logger.error("UPI link monitor could not read watchers; will retry")
                    self.stop_event.wait(5)
                self.stop_event.wait(2)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


link_monitor = LinkMonitor()
