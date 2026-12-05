"""M31: the reload check on a per-tenant thread, so no request thread pays for it.

M26 noticed a store written by another process by checking, on the request path, whether the
tenant's corpus had changed. M30 made that check one row read, which cut its in-service cost 41%
but not its ownership: a request still had to wait its turn for the store before it could be
answered. This module gives a tenant that has been asked about one daemon thread, and the thread
does the checking. A request touches a dictionary.

The visibility bound does not move: a document ingested by another process is served within one
`ATLAS_RELOAD_MS` of the write, because that is the thread's period - the same bound the request
path had. What changes is who waits.

A thread that fails stops rather than spinning: the usual cause is the store being closed under
it at teardown, and a loop retrying that would either spin or hide a real error. The failure is
kept in `errors` so `/v1/metrics` can show a tenant that stopped being checked.

M42: the check is also the only place a serving process grows, so it carries the
`shared_refresh` switch. The default stays the copy: a server holding both arms is not a
thing, and `results/load-rows.md` measures the shared grow under load by swapping this
switch between two servers in two rounds.
"""

from __future__ import annotations

import threading
import time

from .config import Settings

# A soak reloads a few dozen times; a busy tenant could check far more often, so the percentile
# sample is bounded and the count is not.
SAMPLES = 1000


class Reloaders:
    """One daemon thread per served tenant, each waking every `reload_ms` to check its version."""

    def __init__(self, index, settings: Settings) -> None:
        self._index = index
        self._interval = max(settings.reload_ms, 1.0) / 1000.0
        # M42: the one switch a serving process flips, so the shared grow is demonstrated
        # under load instead of only in a bench iteration (default: the copy).
        self._shared = settings.shared_refresh
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._stop = threading.Event()
        self.count = 0
        self.ms_total = 0.0
        self.samples: list[float] = []
        self.outcomes: dict[str, int] = {}
        self.errors: dict[str, str] = {}

    def touch(self, tenant_id: str) -> bool:
        """Start this tenant's checker if it has none; returns whether one was started.

        Called once per request, and the common case is one dictionary lookup - the check it
        replaces was a store round trip on the request's own thread.
        """
        if tenant_id in self._threads or self._stop.is_set():
            return False
        with self._lock:
            if tenant_id in self._threads:
                return False
            thread = threading.Thread(
                target=self._run, args=(tenant_id,), name=f"atlas-reload-{tenant_id}", daemon=True
            )
            self._threads[tenant_id] = thread
            thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        """Ask every checker to finish; a daemon thread also dies with the process."""
        self._stop.set()
        with self._lock:
            threads = list(self._threads.values())
        for thread in threads:
            thread.join(timeout=timeout)

    def stats(self) -> dict:
        """The same shape `/v1/metrics` has carried since M29, plus who pays for the check."""
        with self._lock:
            samples = sorted(self.samples)
            outcomes = dict(self.outcomes)
            errors = dict(self.errors)
            threads = len(self._threads)
            count, total = self.count, self.ms_total

        def percentile(share: float) -> float | None:
            if not samples:
                return None
            return round(samples[min(len(samples) - 1, int(share / 100.0 * len(samples)))], 3)

        return {
            "count": count,
            "sampled": len(samples),
            "total_ms": round(total, 3),
            "p50_ms": percentile(50.0),
            "p95_ms": percentile(95.0),
            "max_ms": round(samples[-1], 3) if samples else None,
            "outcomes": outcomes,
            "threads": threads,
            "interval_ms": round(self._interval * 1000.0, 3),
            "on_request_thread": False,
            "errors": errors,
        }

    def _run(self, tenant_id: str) -> None:
        while not self._stop.wait(self._interval):
            started = time.perf_counter()
            try:
                outcome = self._index.refresh(tenant_id, shared=self._shared)
            except Exception as error:  # the store closed under us, or a broken view
                with self._lock:
                    self.errors[tenant_id] = f"{type(error).__name__}: {error}"
                return
            elapsed = (time.perf_counter() - started) * 1000.0
            with self._lock:
                self.count += 1
                self.ms_total += elapsed
                self.outcomes[outcome] = self.outcomes.get(outcome, 0) + 1
                if len(self.samples) < SAMPLES:
                    self.samples.append(elapsed)
