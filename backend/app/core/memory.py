"""Linux heap trimming and RSS telemetry helpers for memory-constrained containers (512 MB)."""

from __future__ import annotations

import ctypes
import gc
import logging
import sys

perf_logger = logging.getLogger("twiggy.perf")


def _read_rss_mb() -> float:
    if sys.platform != "linux":
        return 0.0
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return int(parts[1]) / 1024.0
    except OSError:
        return 0.0
    return 0.0


def trim_and_log_memory(tag: str = "chat") -> float:
    """Collect cyclic garbage, release free glibc heap pages on Linux, and log VmRSS."""
    gc.collect()
    if sys.platform == "linux":
        try:
            libc = ctypes.CDLL("libc.so.6")
            libc.malloc_trim(0)
        except Exception:  # noqa: BLE001 — non-glibc or restricted env
            pass
    rss_mb = _read_rss_mb()
    perf_logger.info("[mem] tag=%s rss_mb=%.1f", tag, rss_mb)
    return rss_mb
