from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Coroutine, Optional

import numpy as np
from scipy.signal import resample_poly

from audio.dsp import ChannelDSPState, CrossChannelEchoSuppressor
from audio.ring_buffer import RAMRingBufferStore
from config_manager import OPERATOR_MIC_CHANNEL_ID
from models import AppConfig, ChannelConfig, Direction, new_id

logger = logging.getLogger("intercom.audio")


def downsample_block(indata: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """
    Anti-aliased polyphase resampling across all channels simultaneously (axis=0).
    Supports 48kHz->16kHz (Dante/Pro I/F), 44.1kHz->16kHz, 96kHz->16kHz, etc.
    """
    if src_sr == dst_sr or indata.size == 0 or src_sr <= 0 or dst_sr <= 0:
        return indata
    g = math.gcd(int(src_sr), int(dst_sr))
    up = int(dst_sr) // g
    down = int(src_sr) // g
    return resample_poly(indata, up, down, axis=0).astype(np.float32, copy=False)


def _candidate_samplerates(dev: dict[str, Any], target_sr: int) -> list[int]:
    """Order candidate device sample rates favoring hardware native clock (48kHz Dante/Pro first)."""
    raw = [
        int(round(float(dev.get("default_samplerate", 48000) or 48000))),
        48000,
        44100,
        target_sr,
    ]
    seen: set[int] = set()
    out: list[int] = []
    for sr in raw:
        if sr > 0 and sr not in seen:
            seen.add(sr)
            out.append(sr)
    return out

try:
    import sounddevice as sd
except Exception as exc:  # pragma: no cover
    sd = None
    logger.warning("sounddevice unavailable: %s", exc)


@dataclass
class UtterancePacket:
    utterance_id: str
    channel: ChannelConfig
    pcm: np.ndarray
    sample_rate: int
    is_final: bool
    overlap_detected: bool
    replay_clip_id: Optional[str]
    timestamp_ms: int


def list_audio_devices() -> list[dict[str, Any]]:
    if sd is None:
        return []
    devices = []
    try:
        default_in = sd.default.device[0] if sd.default.device else None
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                devices.append(
                    {
                        "index": idx,
                        "name": dev["name"],
                        "max_input_channels": int(dev["max_input_channels"]),
                        "default_samplerate": int(dev.get("default_samplerate", 48000)),
                        "is_default": idx == default_in,
                    }
                )
    except Exception as exc:
        logger.error("Failed to list audio devices: %s", exc)
    return devices


class AudioCaptureManager:
    """
    Captures up to 32 channels (default 8/8 = 16ch) via CoreAudio/PortAudio,
    applies per-channel DSP + VAD + Overlap detection + Cross-channel echo suppression,
    stores optional RAM replay clips, and emits draft/final UtterancePackets to the AI loop.
    """

    def __init__(
        self,
        get_config: Callable[[], AppConfig],
        ring_buffer: RAMRingBufferStore,
        on_utterance: Callable[[UtterancePacket], Coroutine[Any, Any, None]],
        on_meters: Callable[[dict[str, Any]], Coroutine[Any, Any, None]],
    ):
        self.get_config = get_config
        self.ring_buffer = ring_buffer
        self.on_utterance = on_utterance
        self.on_meters = on_meters

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stream: Any = None
        self._running = False
        self._lock = threading.Lock()
        self._dsp: dict[str, ChannelDSPState] = {}
        self._active_utt_ids: dict[str, str] = {}
        self._echo = CrossChannelEchoSuppressor()
        self._last_meter_push = 0.0
        self._device_info: dict[str, Any] = {}
        self._capture_error: Optional[str] = None
        self._active_channels_count = 0
        self._stream_started_ms: int = 0
        self._native_sr: int = 16000

        # Independent Operator Mic stream (never collides with 8x8 Clear-Com Ch 1)
        self._op_stream: Any = None
        self._op_running = False
        self._op_started_ms: int = 0
        self._op_native_sr: int = 16000
        self._op_device_info: dict[str, Any] = {}
        self._op_error: Optional[str] = None
        self._latest_meters: dict[str, dict[str, Any]] = {}

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def is_running(self) -> bool:
        return self._running

    def status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "device": self._device_info,
            "error": self._capture_error,
            "active_channels": self._active_channels_count,
            "operator_mic_running": self._op_running,
            "operator_mic_device": self._op_device_info,
            "operator_mic_error": self._op_error,
        }

    def start(self) -> dict[str, Any]:
        self.stop()
        if sd is None:
            self._capture_error = "sounddevice가 설치되어 있지 않습니다."
            return self.status()

        cfg = self.get_config()
        self.ring_buffer.set_enabled(cfg.audio.ram_replay_enabled)
        self._echo = CrossChannelEchoSuppressor(
            window_ms=cfg.audio.echo_window_ms,
            ratio_threshold=cfg.audio.echo_ratio_threshold,
        )

        try:
            dev_idx = cfg.audio.input_device_index
            dev = sd.query_devices(dev_idx, "input") if dev_idx is not None else sd.query_devices(kind="input")
            max_in = int(dev["max_input_channels"])
            if max_in <= 0:
                raise RuntimeError("선택된 오디오 장치에 입력 채널이 없습니다.")

            # Determine required hardware channels for 8x8 intercom (excluding dedicated OP-MIC)
            enabled_chs = [c for c in cfg.channels if c.id != OPERATOR_MIC_CHANNEL_ID and c.enabled and not c.muted]
            highest_phys = max((c.physical_input or 1 for c in enabled_chs), default=1)
            open_channels = min(max_in, max(1, min(highest_phys, cfg.audio.max_channels)))

            # Build per-channel DSP state (preserve OP-MIC state if running)
            with self._lock:
                for ch in cfg.channels:
                    if ch.id != OPERATOR_MIC_CHANNEL_ID:
                        self._dsp[ch.id] = ChannelDSPState(preset=ch.preset, sample_rate=cfg.audio.sample_rate)
                        self._active_utt_ids.pop(ch.id, None)

            # Open stream at device's native sample rate (e.g. 48kHz Dante/Pro I/F) and resample internally to 16kHz
            last_exc: Optional[Exception] = None
            opened_stream = None
            opened_sr = cfg.audio.sample_rate
            for sr in _candidate_samplerates(dev, cfg.audio.sample_rate):
                try:
                    blocksize = int(sr * 0.04)  # 40ms frames
                    stream = sd.InputStream(
                        device=dev_idx,
                        channels=open_channels,
                        samplerate=sr,
                        blocksize=blocksize,
                        dtype="float32",
                        callback=self._audio_callback,
                    )
                    stream.start()
                    opened_stream = stream
                    opened_sr = sr
                    break
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Sample rate %d Hz rejected on %s (%s); trying next...", sr, dev["name"], exc)

            if opened_stream is None:
                raise RuntimeError(f"오디오 장치를 열 수 없습니다: {last_exc}")

            self._native_sr = opened_sr
            self._device_info = {
                "index": dev_idx,
                "name": dev["name"],
                "opened_channels": open_channels,
                "max_input_channels": max_in,
                "native_samplerate": opened_sr,
                "sample_rate": cfg.audio.sample_rate,
            }
            self._active_channels_count = open_channels
            self._capture_error = None
            self._stream = opened_stream
            self._stream_started_ms = int(time.time() * 1000)
            self._running = True
            logger.info(
                "Audio capture started on %s (%d ch @ %d Hz -> %d Hz)",
                dev["name"],
                open_channels,
                opened_sr,
                cfg.audio.sample_rate,
            )
        except Exception as exc:
            self._capture_error = str(exc)
            self._running = False
            logger.error("Failed to start audio capture: %s", exc)
        return self.status()

    def _push_reset_meters(self, channel_ids: list[str]) -> None:
        zero = {"db": -96.0, "rms": 0.0, "speaking": False, "suppressed": False}
        with self._lock:
            for cid in channel_ids:
                self._latest_meters[cid] = dict(zero)
            merged = dict(self._latest_meters)
        if self._loop is not None:
            payload = {"meters": merged, "overlap": False, "timestamp_ms": int(time.time() * 1000)}
            try:
                asyncio.run_coroutine_threadsafe(self.on_meters(payload), self._loop)
            except Exception:
                pass

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        cfg = self.get_config()
        reset_ids = [c.id for c in cfg.channels if c.id != OPERATOR_MIC_CHANNEL_ID]
        with self._lock:
            for cid in list(self._latest_meters.keys()):
                if cid != OPERATOR_MIC_CHANNEL_ID and cid not in reset_ids:
                    reset_ids.append(cid)
        self._push_reset_meters(reset_ids)

    def start_operator_mic(self) -> dict[str, Any]:
        """Start dedicated Operator Mic stream routed exclusively to ch_op_mic (separate from 8x8)."""
        self.stop_operator_mic()
        if sd is None:
            self._op_error = "sounddevice가 설치되어 있지 않습니다."
            return self.status()

        cfg = self.get_config()
        self.ring_buffer.set_enabled(cfg.audio.ram_replay_enabled)
        op_ch = next((c for c in cfg.channels if c.id == OPERATOR_MIC_CHANNEL_ID), None)
        if op_ch is None:
            self._op_error = "오퍼레이터 마이크 채널 설정을 찾을 수 없습니다."
            return self.status()

        try:
            dev_idx = cfg.audio.operator_mic_device_index
            dev = sd.query_devices(dev_idx, "input") if dev_idx is not None else sd.query_devices(kind="input")
            max_in = int(dev["max_input_channels"])
            if max_in <= 0:
                raise RuntimeError("선택된 오퍼레이터 마이크 장치에 입력 채널이 없습니다.")

            req_ch = max(1, min(cfg.audio.operator_mic_input_channel, max_in))
            with self._lock:
                self._dsp[OPERATOR_MIC_CHANNEL_ID] = ChannelDSPState(
                    preset=op_ch.preset, sample_rate=cfg.audio.sample_rate
                )
                self._active_utt_ids.pop(OPERATOR_MIC_CHANNEL_ID, None)

            last_exc: Optional[Exception] = None
            opened_stream = None
            opened_sr = cfg.audio.sample_rate
            for sr in _candidate_samplerates(dev, cfg.audio.sample_rate):
                try:
                    blocksize = int(sr * 0.04)
                    stream = sd.InputStream(
                        device=dev_idx,
                        channels=req_ch,
                        samplerate=sr,
                        blocksize=blocksize,
                        dtype="float32",
                        callback=self._operator_mic_callback,
                    )
                    stream.start()
                    opened_stream = stream
                    opened_sr = sr
                    break
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Operator mic sample rate %d Hz rejected on %s (%s); trying next...", sr, dev["name"], exc)

            if opened_stream is None:
                raise RuntimeError(f"오퍼레이터 마이크 장치를 열 수 없습니다: {last_exc}")

            self._op_native_sr = opened_sr
            self._op_device_info = {
                "index": dev_idx,
                "name": dev["name"],
                "channel": req_ch,
                "native_samplerate": opened_sr,
                "sample_rate": cfg.audio.sample_rate,
            }
            self._op_error = None
            self._op_stream = opened_stream
            self._op_started_ms = int(time.time() * 1000)
            self._op_running = True
            logger.info(
                "Operator Mic started on %s (ch %d @ %d Hz -> %d Hz)",
                dev["name"],
                req_ch,
                opened_sr,
                cfg.audio.sample_rate,
            )
        except Exception as exc:
            self._op_error = str(exc)
            self._op_running = False
            logger.error("Failed to start Operator Mic: %s", exc)
        return self.status()

    def stop_operator_mic(self) -> None:
        self._op_running = False
        if self._op_stream is not None:
            try:
                self._op_stream.stop()
                self._op_stream.close()
            except Exception:
                pass
            self._op_stream = None
        self._push_reset_meters([OPERATOR_MIC_CHANNEL_ID])

    def stop_all(self) -> None:
        self.stop()
        self.stop_operator_mic()

    def _operator_mic_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if not self._op_running:
            return
        cfg = self.get_config()
        now_ms = int(time.time() * 1000)
        if (now_ms - self._op_started_ms) < 400:
            return

        ch = next((c for c in cfg.channels if c.id == OPERATOR_MIC_CHANNEL_ID), None)
        if ch is None or not ch.enabled or ch.muted:
            with self._lock:
                st = self._dsp.get(OPERATOR_MIC_CHANNEL_ID)
                if st is not None:
                    st.is_speaking = False
                    st.speech_chunks = []
                    st.voiced_frame_count = 0
                    st.consecutive_voice_frames = 0
            self._push_reset_meters([OPERATOR_MIC_CHANNEL_ID])
            return

        phys_idx = min(max(0, cfg.audio.operator_mic_input_channel - 1), indata.shape[1] - 1)
        raw_mono = indata[:, phys_idx]
        if self._op_native_sr != cfg.audio.sample_rate:
            raw_mono = downsample_block(raw_mono, self._op_native_sr, cfg.audio.sample_rate)

        with self._lock:
            state = self._dsp.get(OPERATOR_MIC_CHANNEL_ID)
            if state is None:
                state = ChannelDSPState(preset=ch.preset, sample_rate=cfg.audio.sample_rate)
                self._dsp[OPERATOR_MIC_CHANNEL_ID] = state
            elif state.preset != ch.preset:
                state.configure_filter(ch.preset)

            filt, rms, db = state.process_frame(raw_mono, gain_db=ch.gain_db)
            effective_thresh = max(ch.vad_threshold, state.noise_floor * 2.6)
            frame_voiced = rms >= effective_thresh
            if not state.is_speaking and not frame_voiced:
                state.noise_floor = state.noise_floor * 0.96 + rms * 0.04

            if frame_voiced:
                state.consecutive_voice_frames += 1
            else:
                state.consecutive_voice_frames = 0

            if not state.is_speaking:
                state.pre_roll_chunks.append(filt.copy())
                if len(state.pre_roll_chunks) > 4:
                    state.pre_roll_chunks.pop(0)
                if state.consecutive_voice_frames >= 3:
                    state.is_speaking = True
                    state.speech_start_ms = now_ms - 120
                    state.last_voice_ms = now_ms
                    state.last_draft_ms = now_ms
                    state.voiced_frame_count = state.consecutive_voice_frames
                    state.speech_chunks = list(state.pre_roll_chunks)
                    state.pre_roll_chunks = []
                    self._active_utt_ids[ch.id] = new_id("utt")
            else:
                state.speech_chunks.append(filt.copy())
                if frame_voiced:
                    state.last_voice_ms = now_ms
                    state.voiced_frame_count += 1

            self._latest_meters[ch.id] = {
                "db": round(db, 1),
                "rms": round(rms, 4),
                "speaking": state.is_speaking,
                "suppressed": False,
            }

            if state.is_speaking:
                utt_id = self._active_utt_ids.get(ch.id) or new_id("utt")
                dur_ms = now_ms - state.speech_start_ms
                silence_ms = now_ms - state.last_voice_ms
                should_finalize = (
                    silence_ms >= cfg.audio.silence_finalize_ms
                    or dur_ms >= int(cfg.audio.max_utterance_sec * 1000)
                )
                if should_finalize:
                    pcm = np.concatenate(state.speech_chunks) if state.speech_chunks else np.zeros(0, dtype=np.float32)
                    voiced_frames = state.voiced_frame_count
                    state.is_speaking = False
                    state.speech_chunks = []
                    state.voiced_frame_count = 0
                    state.consecutive_voice_frames = 0
                    self._active_utt_ids.pop(ch.id, None)
                    if voiced_frames >= 6 and pcm.size >= int(cfg.audio.sample_rate * 0.35):
                        clip_id = self.ring_buffer.save_utterance_clip(utt_id, pcm)
                        self._dispatch_utterance(
                            UtterancePacket(
                                utterance_id=utt_id,
                                channel=ch,
                                pcm=pcm,
                                sample_rate=cfg.audio.sample_rate,
                                is_final=True,
                                overlap_detected=False,
                                replay_clip_id=clip_id,
                                timestamp_ms=now_ms,
                            )
                        )
                elif (
                    cfg.ai.enable_draft_streaming
                    and state.voiced_frame_count >= 10
                    and dur_ms >= 900
                    and (now_ms - state.last_draft_ms) >= 1000
                ):
                    state.last_draft_ms = now_ms
                    pcm = np.concatenate(state.speech_chunks)
                    self._dispatch_utterance(
                        UtterancePacket(
                            utterance_id=utt_id,
                            channel=ch,
                            pcm=pcm,
                            sample_rate=cfg.audio.sample_rate,
                            is_final=False,
                            overlap_detected=False,
                            replay_clip_id=None,
                            timestamp_ms=now_ms,
                        )
                    )

            meters_snapshot = dict(self._latest_meters)

        now_mono = time.monotonic()
        if now_mono - self._last_meter_push >= 0.08 and self._loop is not None:
            self._last_meter_push = now_mono
            payload = {"meters": meters_snapshot, "overlap": False, "timestamp_ms": now_ms}
            asyncio.run_coroutine_threadsafe(self.on_meters(payload), self._loop)

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if not self._running:
            return
        cfg = self.get_config()
        now_ms = int(time.time() * 1000)
        # Warmup gate: ignore first 400ms after mic/interface open to suppress power-on DC click/pop
        if (now_ms - self._stream_started_ms) < 400:
            return
        # Vectorized downsample across all hardware channels in one shot (e.g. 48kHz Dante -> 16kHz)
        block = (
            downsample_block(indata, self._native_sr, cfg.audio.sample_rate)
            if self._native_sr != cfg.audio.sample_rate
            else indata
        )
        hw_channels = block.shape[1]
        active_speaking_ids: list[str] = []
        meters: dict[str, dict[str, Any]] = {}

        with self._lock:
            # First pass: DSP + RMS + RX energy recording for cross-channel echo suppression
            processed: dict[str, tuple[ChannelConfig, ChannelDSPState, np.ndarray, float, float]] = {}
            for ch in cfg.channels:
                if ch.id == OPERATOR_MIC_CHANNEL_ID:
                    continue
                state = self._dsp.get(ch.id)
                if state is None:
                    state = ChannelDSPState(preset=ch.preset, sample_rate=cfg.audio.sample_rate)
                    self._dsp[ch.id] = state
                elif state.preset != ch.preset:
                    state.configure_filter(ch.preset)

                if not ch.enabled or ch.muted or ch.physical_input is None:
                    meters[ch.id] = {"db": -96.0, "rms": 0.0, "speaking": False, "suppressed": False}
                    continue

                phys_idx = ch.physical_input - 1
                if phys_idx < 0 or phys_idx >= hw_channels:
                    meters[ch.id] = {"db": -96.0, "rms": 0.0, "speaking": False, "suppressed": False}
                    continue

                raw_mono = block[:, phys_idx]
                filt, rms, db = state.process_frame(raw_mono, gain_db=ch.gain_db)
                if ch.direction == Direction.RX_OVERSEAS and rms >= ch.vad_threshold:
                    self._echo.record_rx(now_ms, rms)
                processed[ch.id] = (ch, state, filt, rms, db)

            # Second pass: Debounced Adaptive VAD + Echo suppression + Overlap detection
            for ch_id, (ch, state, filt, rms, db) in processed.items():
                suppressed = (
                    cfg.audio.echo_suppression_enabled
                    and self._echo.is_likely_bleed(ch.direction, now_ms, rms)
                )
                state.echo_suppressed = suppressed

                # Track ambient noise floor smoothly while not speaking
                effective_thresh = max(ch.vad_threshold, state.noise_floor * 2.6)
                frame_voiced = (rms >= effective_thresh) and not suppressed
                if not state.is_speaking and not frame_voiced:
                    state.noise_floor = state.noise_floor * 0.96 + rms * 0.04

                if frame_voiced:
                    state.consecutive_voice_frames += 1
                else:
                    state.consecutive_voice_frames = 0

                if not state.is_speaking:
                    # Keep 160ms pre-roll (4 frames) so word onset isn't clipped
                    state.pre_roll_chunks.append(filt.copy())
                    if len(state.pre_roll_chunks) > 4:
                        state.pre_roll_chunks.pop(0)
                    # Require 3 consecutive active frames (~120ms) to ignore mic-toggle clicks & transient taps
                    if state.consecutive_voice_frames >= 3:
                        state.is_speaking = True
                        state.speech_start_ms = now_ms - 120
                        state.last_voice_ms = now_ms
                        state.last_draft_ms = now_ms
                        state.voiced_frame_count = state.consecutive_voice_frames
                        state.speech_chunks = list(state.pre_roll_chunks)
                        state.pre_roll_chunks = []
                        self._active_utt_ids[ch.id] = new_id("utt")
                        active_speaking_ids.append(ch.id)
                else:
                    state.speech_chunks.append(filt.copy())
                    if frame_voiced:
                        state.last_voice_ms = now_ms
                        state.voiced_frame_count += 1
                    active_speaking_ids.append(ch.id)

                meters[ch.id] = {
                    "db": round(db, 1),
                    "rms": round(rms, 4),
                    "speaking": state.is_speaking,
                    "suppressed": suppressed,
                }

            overlap_now = cfg.audio.overlap_detection_enabled and (len(active_speaking_ids) >= 2)

            # Third pass: emit drafts and finalized utterances
            for ch_id, (ch, state, _, _, _) in processed.items():
                if not state.is_speaking:
                    continue
                utt_id = self._active_utt_ids.get(ch.id) or new_id("utt")
                dur_ms = now_ms - state.speech_start_ms
                silence_ms = now_ms - state.last_voice_ms
                should_finalize = (
                    silence_ms >= cfg.audio.silence_finalize_ms
                    or dur_ms >= int(cfg.audio.max_utterance_sec * 1000)
                )

                if should_finalize:
                    pcm = np.concatenate(state.speech_chunks) if state.speech_chunks else np.zeros(0, dtype=np.float32)
                    voiced_frames = state.voiced_frame_count
                    state.is_speaking = False
                    state.speech_chunks = []
                    state.voiced_frame_count = 0
                    state.consecutive_voice_frames = 0
                    self._active_utt_ids.pop(ch.id, None)
                    # Require >= 6 actual voiced frames (~240ms of real speech) to prevent noise/click hallucinations
                    if voiced_frames >= 6 and pcm.size >= int(cfg.audio.sample_rate * 0.35):
                        clip_id = self.ring_buffer.save_utterance_clip(utt_id, pcm)
                        pkt = UtterancePacket(
                            utterance_id=utt_id,
                            channel=ch,
                            pcm=pcm,
                            sample_rate=cfg.audio.sample_rate,
                            is_final=True,
                            overlap_detected=overlap_now,
                            replay_clip_id=clip_id,
                            timestamp_ms=now_ms,
                        )
                        self._dispatch_utterance(pkt)
                elif (
                    cfg.ai.enable_draft_streaming
                    and state.voiced_frame_count >= 10
                    and dur_ms >= 900
                    and (now_ms - state.last_draft_ms) >= 1000
                ):
                    state.last_draft_ms = now_ms
                    pcm = np.concatenate(state.speech_chunks)
                    pkt = UtterancePacket(
                        utterance_id=utt_id,
                        channel=ch,
                        pcm=pcm,
                        sample_rate=cfg.audio.sample_rate,
                        is_final=False,
                        overlap_detected=overlap_now,
                        replay_clip_id=None,
                        timestamp_ms=now_ms,
                    )
                    self._dispatch_utterance(pkt)

        # Merge into shared meters and push at ~12Hz
        with self._lock:
            self._latest_meters.update(meters)
            merged_meters = dict(self._latest_meters)

        now_mono = time.monotonic()
        if now_mono - self._last_meter_push >= 0.08 and self._loop is not None:
            self._last_meter_push = now_mono
            payload = {"meters": merged_meters, "overlap": overlap_now, "timestamp_ms": now_ms}
            asyncio.run_coroutine_threadsafe(self.on_meters(payload), self._loop)

    def _dispatch_utterance(self, pkt: UtterancePacket) -> None:
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self.on_utterance(pkt), self._loop)
