from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

from models import Direction, InputPreset


@dataclass
class ChannelDSPState:
    preset: InputPreset
    sample_rate: int = 16000
    sos: Optional[np.ndarray] = None
    zi: Optional[np.ndarray] = None
    # VAD utterance tracking
    is_speaking: bool = False
    speech_chunks: list[np.ndarray] = field(default_factory=list)
    pre_roll_chunks: list[np.ndarray] = field(default_factory=list)
    consecutive_voice_frames: int = 0
    voiced_frame_count: int = 0
    speech_start_ms: int = 0
    last_voice_ms: int = 0
    last_draft_ms: int = 0
    current_rms: float = 0.0
    peak_db: float = -96.0
    noise_floor: float = 0.005
    echo_suppressed: bool = False

    def __post_init__(self) -> None:
        self.configure_filter(self.preset)

    def configure_filter(self, preset: InputPreset) -> None:
        self.preset = preset
        nyq = self.sample_rate / 2.0
        if preset == InputPreset.INTERCOM:
            # Clear-Com / LAON 4-wire narrowband voice clarity: 280Hz - 3800Hz
            self.sos = butter(4, [280.0 / nyq, min(3800.0 / nyq, 0.95)], btype="bandpass", output="sos")
            self.zi = sosfilt_zi(self.sos) * 0.0
        elif preset == InputPreset.SPEECH_OVER_MUSIC:
            # Aggressive vocal presence focus: 400Hz - 3200Hz to cut PA sub-bass and cymbals
            self.sos = butter(4, [400.0 / nyq, min(3200.0 / nyq, 0.95)], btype="bandpass", output="sos")
            self.zi = sosfilt_zi(self.sos) * 0.0
        else:
            # Gentle high-pass only (80Hz rumble removal)
            self.sos = butter(2, 80.0 / nyq, btype="highpass", output="sos")
            self.zi = sosfilt_zi(self.sos) * 0.0

    def process_frame(self, pcm: np.ndarray, gain_db: float = 0.0) -> tuple[np.ndarray, float, float]:
        """Apply gain trim, preset bandpass filter, and compute RMS / dBFS."""
        if pcm.size == 0:
            return pcm, 0.0, -96.0
        x = pcm.astype(np.float32, copy=False)
        if abs(gain_db) > 0.05:
            x = x * (10.0 ** (gain_db / 20.0))
        if self.sos is not None and self.zi is not None:
            x, self.zi = sosfilt(self.sos, x, zi=self.zi)
            x = x.astype(np.float32, copy=False)
        np.clip(x, -1.0, 1.0, out=x)
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
        peak = float(np.max(np.abs(x)) + 1e-9)
        db = max(-96.0, 20.0 * math.log10(peak))
        self.current_rms = rms
        self.peak_db = db
        return x, rms, db


class CrossChannelEchoSuppressor:
    """
    Suppresses Clear-Com RX -> LAON TX bleed/loopback double transcription.
    When an overseas RX channel is actively speaking with stronger energy within
    `window_ms`, a weaker simultaneous TX channel can be flagged as bleed.
    """

    def __init__(self, window_ms: int = 90, ratio_threshold: float = 0.55):
        self.window_ms = window_ms
        self.ratio_threshold = ratio_threshold
        self._last_rx_activity: list[tuple[int, float]] = []  # (timestamp_ms, rms)

    def record_rx(self, now_ms: int, rms: float) -> None:
        self._last_rx_activity.append((now_ms, rms))
        cutoff = now_ms - max(self.window_ms * 2, 250)
        if len(self._last_rx_activity) > 64:
            self._last_rx_activity = [(t, r) for t, r in self._last_rx_activity if t >= cutoff]

    def is_likely_bleed(self, direction: Direction, now_ms: int, rms: float) -> bool:
        if direction != Direction.TX_LOCAL:
            return False
        cutoff = now_ms - self.window_ms
        max_rx = 0.0
        for t, r in self._last_rx_activity:
            if t >= cutoff and r > max_rx:
                max_rx = r
        if max_rx <= 0.005:
            return False
        # If local TX energy is significantly weaker than simultaneous overseas RX, treat as 4-wire bleed
        return rms < (max_rx * self.ratio_threshold)
