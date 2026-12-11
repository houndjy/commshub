from __future__ import annotations

import asyncio
import itertools
import logging
import queue
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger("intercom.mlx_queue")

# Lower number = higher priority on Apple Silicon Metal GPU
PRIORITY_STT_FINAL = 1
PRIORITY_STT_DRAFT = 2
PRIORITY_TRANSLATION = 3
PRIORITY_PRELOAD = 4


class DroppedDraftError(Exception):
    """Raised when a low-value draft STT task is skipped due to GPU backpressure."""


class MLXGPUQueue:
    """
    Single-threaded priority queue that serializes ALL Apple Silicon MLX Metal GPU work
    (both mlx-whisper STT and mlx-lm Translation) to guarantee:
      1. Zero concurrent Metal command-buffer crashes under multi-channel (8x8 / 32x32) load.
      2. Strict priority ordering: STT Final (1) > STT Draft (2) > Translation (3) > Preload (4).
      3. Automatic Draft shedding when the GPU is already busy, keeping Final latency minimal.
    """

    def __init__(self) -> None:
        self._pq: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        self._busy = False
        self._state_lock = threading.Lock()
        self._dropped_drafts = 0
        self._completed = 0
        self._active_label: str = "idle"
        self._thread = threading.Thread(target=self._worker_loop, name="mlx-gpu-worker", daemon=True)
        self._thread.start()

    def _worker_loop(self) -> None:
        while True:
            item = self._pq.get()
            if item is None:
                self._pq.task_done()
                break
            _, _, label, fn, args, kwargs, loop, fut = item
            with self._state_lock:
                self._busy = True
                self._active_label = label
            try:
                result = fn(*args, **kwargs)
                with self._state_lock:
                    self._completed += 1
                if not fut.done():
                    loop.call_soon_threadsafe(fut.set_result, result)
            except Exception as exc:
                if not fut.done():
                    loop.call_soon_threadsafe(fut.set_exception, exc)
            finally:
                with self._state_lock:
                    self._busy = False
                    self._active_label = "idle"
                self._pq.task_done()

    async def submit(
        self,
        priority: int,
        label: str,
        fn: Callable[..., Any],
        *args: Any,
        drop_if_busy: bool = False,
        **kwargs: Any,
    ) -> Any:
        loop = asyncio.get_running_loop()
        with self._state_lock:
            is_congested = self._busy or not self._pq.empty()
            if drop_if_busy and is_congested:
                self._dropped_drafts += 1
                raise DroppedDraftError(f"Skipped {label} because MLX GPU queue is busy")

        fut: asyncio.Future = loop.create_future()
        seq = next(self._seq)
        self._pq.put((priority, seq, label, fn, args, kwargs, loop, fut))
        return await fut

    def stats(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "busy": self._busy,
                "active_task": self._active_label,
                "queued": self._pq.qsize(),
                "completed": self._completed,
                "dropped_drafts": self._dropped_drafts,
            }


# Shared process-wide singleton for all MLX Metal operations
mlx_gpu_queue = MLXGPUQueue()
