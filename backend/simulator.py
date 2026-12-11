from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Any, Callable, Coroutine, Optional

import numpy as np

from audio.ring_buffer import RAMRingBufferStore
from models import AppConfig, new_id


SIM_SCENARIO = [
    ("ch_rx_1", "en", "Standby Camera 2 and VTR Playback, Cue 14 coming up in ten seconds.", "카메라 2와 VTR 플레이백 스탠바이, 큐 14 10초 뒤 들어갑니다."),
    ("ch_tx_1", "ko", "네, 카메라 2 스탠바이 완료. 라온 4번 채널 확인했습니다.", "Copy, Camera 2 standing by. Confirmed on LAON channel 4."),
    ("ch_rx_3", "en", "FOH check on Clear-Com, can we bring up the host lapel mic plus 3 dB on DiGiCo?", "FOH Clear-Com 체크, DiGiCo에서 진행자 핀마이크 3dB 올려줄 수 있나요?"),
    ("ch_tx_3", "ko", "네, DiGiCo 호스트 마이크 3dB 올렸습니다. IFB 레벨 정상입니다.", "Copy, host mic up 3 dB on DiGiCo. IFB level looks good."),
    ("ch_rx_1", "en", "Ready Camera 2... and GO! Take Camera 2, roll QLab video.", "카메라 2 레디... 고! 카메라 2 테이크, QLab 영상 롤."),
    ("ch_rx_4", "en", "Camera 2 is live on PGM, lower third graphics ready on preview.", "카메라 2 PGM 송출 중, 프리뷰에 하단 자막(Lower Third) 준비 완료."),
    ("ch_tx_2", "ko", "국내 TD 확인. 클리어컴 리턴 음질 깨끗합니다. 다음 큐 15 스탠바이 할게요.", "Local TD copy. Clear-Com return audio is clean. Standing by for Cue 15."),
    ("ch_rx_5", "en", "Lighting desk Standby blackout cue 18, wait for Stage Manager.", "조명 콘솔 암전 큐 18 스탠바이, 무대감독 신호 대기하세요."),
    ("ch_rx_6", "en", "Stage clear! Talent is on mark, ready for intro.", "무대 클리어! 출연자 위치 완료, 인트로 준비됐습니다."),
    ("ch_rx_1", "en", "Standby audio, standby lighting... GO Cue 18!", "오디오 스탠바이, 조명 스탠바이... 큐 18 고!"),
]


class BroadcastSimulator:
    """Simulates realistic Clear-Com RX ↔ LAON TX multi-channel live intercom traffic for instant testing."""

    def __init__(
        self,
        get_config: Callable[[], AppConfig],
        ring_buffer: RAMRingBufferStore,
        on_simulated_line: Callable[..., Coroutine[Any, Any, None]],
        on_meters: Callable[[dict[str, Any]], Coroutine[Any, Any, None]],
    ):
        self.get_config = get_config
        self.ring_buffer = ring_buffer
        self.on_simulated_line = on_simulated_line
        self.on_meters = on_meters
        self._task: Optional[asyncio.Task] = None
        self._meter_task: Optional[asyncio.Task] = None
        self.running = False
        self._active_ch_id: Optional[str] = None
        self._idx = 0

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._run_loop())
        self._meter_task = asyncio.create_task(self._meter_loop())

    def stop(self) -> None:
        self.running = False
        self._active_ch_id = None
        for t in (self._task, self._meter_task):
            if t is not None:
                t.cancel()
        self._task = None
        self._meter_task = None

    @staticmethod
    def _make_demo_beep_pcm(sample_rate: int = 16000, freq: float = 660.0) -> np.ndarray:
        t = np.linspace(0, 1.2, int(sample_rate * 1.2), dtype=np.float32)
        env = np.minimum(1.0, t * 20) * np.minimum(1.0, (1.2 - t) * 10)
        tone = 0.12 * np.sin(2 * math.pi * freq * t) * env
        noise = 0.005 * np.random.randn(t.size).astype(np.float32)
        return (tone + noise).astype(np.float32)

    async def _run_loop(self) -> None:
        try:
            while self.running:
                ch_id, src_lang, orig_text, pre_trans = SIM_SCENARIO[self._idx % len(SIM_SCENARIO)]
                self._idx += 1
                utt_id = new_id("sim")
                self._active_ch_id = ch_id

                # Emit draft first (mimics SHOWCOMM ~0.6s streaming draft)
                words = orig_text.split()
                half = " ".join(words[: max(2, len(words) // 2)]) + "..."
                await self.on_simulated_line(
                    utterance_id=utt_id,
                    channel_id=ch_id,
                    source_lang=src_lang,
                    text=half,
                    preset_translation="",
                    is_final=False,
                    overlap=(self._idx % 5 == 0),
                    replay_clip_id=None,
                )
                await asyncio.sleep(0.75)
                if not self.running:
                    break

                # Save synthetic audio clip in RAM ring buffer so Instant Replay works in demo
                clip_id = self.ring_buffer.save_utterance_clip(
                    utt_id,
                    self._make_demo_beep_pcm(freq=580.0 if src_lang == "en" else 440.0),
                )
                tgt_lang = "ko" if src_lang == "en" else "en"
                await self.on_simulated_line(
                    utterance_id=utt_id,
                    channel_id=ch_id,
                    source_lang=src_lang,
                    text=orig_text,
                    preset_translation={tgt_lang: pre_trans},
                    is_final=True,
                    overlap=(self._idx % 5 == 0),
                    replay_clip_id=clip_id,
                )
                self._active_ch_id = None
                await asyncio.sleep(random.uniform(2.6, 4.2))
        except asyncio.CancelledError:
            pass

    async def _meter_loop(self) -> None:
        try:
            while self.running:
                cfg = self.get_config()
                meters = {}
                for ch in cfg.channels:
                    if ch.id == self._active_ch_id:
                        db = round(random.uniform(-14.0, -3.5), 1)
                        meters[ch.id] = {"db": db, "rms": 0.25, "speaking": True, "suppressed": False}
                    elif ch.enabled:
                        db = round(random.uniform(-58.0, -48.0), 1)
                        meters[ch.id] = {"db": db, "rms": 0.002, "speaking": False, "suppressed": False}
                    else:
                        meters[ch.id] = {"db": -96.0, "rms": 0.0, "speaking": False, "suppressed": False}
                await self.on_meters({"meters": meters, "overlap": False, "timestamp_ms": int(time.time() * 1000)})
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            pass
