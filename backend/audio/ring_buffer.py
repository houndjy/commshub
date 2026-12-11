from __future__ import annotations

import io
import threading
import time
import wave
from collections import OrderedDict
from typing import Optional

import numpy as np


class RAMRingBufferStore:
    """
    Privacy-safe RAM-only audio store for Instant Replay ('What did they just say?').
    Never writes audio to disk. Disabling immediately wipes all audio buffers from RAM.
    """

    def __init__(self, sample_rate: int = 16000, max_seconds: int = 60, max_clips: int = 120):
        self.sample_rate = sample_rate
        self.max_seconds = max_seconds
        self.max_clips = max_clips
        self.enabled = True
        self._lock = threading.Lock()
        self._clips: OrderedDict[str, tuple[int, bytes]] = OrderedDict()  # clip_id -> (created_ms, wav_bytes)

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.enabled = enabled
            if not enabled:
                self._clips.clear()

    def clear(self) -> None:
        with self._lock:
            self._clips.clear()

    def save_utterance_clip(self, clip_id: str, pcm_float32: np.ndarray) -> Optional[str]:
        if not self.enabled or pcm_float32.size == 0:
            return None
        # Convert float32 [-1, 1] -> int16 WAV in memory
        clipped = np.clip(pcm_float32, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())
        wav_bytes = buf.getvalue()
        now_ms = int(time.time() * 1000)

        with self._lock:
            if not self.enabled:
                return None
            self._clips[clip_id] = (now_ms, wav_bytes)
            # Prune by count and age
            cutoff = now_ms - (self.max_seconds * 1000 * 3)  # keep recent utterance clips up to 3x window
            while len(self._clips) > self.max_clips:
                self._clips.popitem(last=False)
            stale = [cid for cid, (ts, _) in self._clips.items() if ts < cutoff]
            for cid in stale:
                self._clips.pop(cid, None)
        return clip_id

    def get_clip_wav(self, clip_id: str) -> Optional[bytes]:
        with self._lock:
            item = self._clips.get(clip_id)
            return item[1] if item else None

    def stats(self) -> dict:
        with self._lock:
            total_bytes = sum(len(b) for _, b in self._clips.values())
            return {
                "enabled": self.enabled,
                "clip_count": len(self._clips),
                "ram_kb": round(total_bytes / 1024.0, 1),
            }
