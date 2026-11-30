"""Resident memory readings, so a claim about leaks or copy cost is measured (M33, L23).

Every soak report used to say "a leak or an unbounded cache would show here as growth" while
measuring only latency, and L23 called the copy-on-write growth's memory "the cost that is left"
without a number behind it. This module supplies the reading: one portable RSS call, and a
sampler thread for a run long enough that per-request growth would be visible.

What it is and is not good for. A sampler sees steady state and trend - is anything climbing
across ten minutes - and can miss a peak shorter than its interval, so it cannot see a 2 ms
allocation peak; `bench/memory.py` brackets those with a reading taken before and after the
window instead. Resident memory also moves for reasons that are not the program's (the allocator
keeping freed pages, the interpreter growing a heap), which is why the number that matters is a
delta over a long run rather than a single reading.
"""

from __future__ import annotations

import statistics
import sys
import threading
import time

_SAMPLER_STATE: list = []


def _rss_windows() -> int | None:
    """Working set from `GetProcessMemoryInfo`, through PSAPI."""
    import ctypes

    try:
        if not _SAMPLER_STATE:
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            psapi = ctypes.WinDLL("psapi")
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(Counters),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            _SAMPLER_STATE.extend([psapi, kernel32, Counters])
        psapi, kernel32, counters_type = _SAMPLER_STATE
        counters = counters_type()
        counters.cb = ctypes.sizeof(counters)
        answered = psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return int(counters.WorkingSetSize) if answered else None
    except (OSError, AttributeError):
        return None


def _rss_posix() -> int | None:
    """Resident set from `/proc/self/statm`, in pages."""
    try:
        with open("/proc/self/statm", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
    except (OSError, IndexError, ValueError):
        return None
    return pages * 4096


def rss_bytes() -> int | None:
    """This process's resident set, or None where the platform does not expose it."""
    return _rss_windows() if sys.platform == "win32" else _rss_posix()


def mb(value: int | float | None) -> float | None:
    """Bytes as MB, so reports carry the same unit as the rest of the project."""
    return None if value is None else round(value / (1024 * 1024), 1)


class MemSampler:
    """Sample this process's RSS every `interval` seconds while something else runs."""

    def __init__(self, interval: float = 0.5) -> None:
        self.interval = interval
        self.samples: list[tuple[float, int]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self, started: float) -> None:
        while not self._stop.is_set():
            value = rss_bytes()
            if value is not None:
                self.samples.append((time.perf_counter() - started, value))
            self._stop.wait(self.interval)

    def start(self) -> MemSampler:
        started = time.perf_counter()
        self._thread = threading.Thread(target=self._run, args=(started,), daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def summary(self) -> dict:
        """Start, end, min, max and the change, in MB; empty-shaped when nothing was sampled."""
        if not self.samples:
            return {"samples": 0, "platform_supported": False}
        values = [value for _, value in self.samples]
        first, last = values[0], values[-1]
        buckets: dict[int, list[int]] = {}
        for offset, value in self.samples:
            buckets.setdefault(int(offset // 60), []).append(value)
        per_minute = [
            round(statistics.fmean(bucket) / (1024 * 1024), 1)
            for _, bucket in sorted(buckets.items())
        ]
        return {
            "samples": len(values),
            "interval_s": self.interval,
            "span_s": round(self.samples[-1][0], 1),
            "start_mb": round(first / (1024 * 1024), 1),
            "end_mb": round(last / (1024 * 1024), 1),
            "min_mb": round(min(values) / (1024 * 1024), 1),
            "max_mb": round(max(values) / (1024 * 1024), 1),
            "growth_mb": round((last - first) / (1024 * 1024), 1),
            "peak_over_start_mb": round((max(values) - first) / (1024 * 1024), 1),
            "per_minute_mb": per_minute,
        }
