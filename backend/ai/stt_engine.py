from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import platform
import re
import sys
import threading
import time
import wave
from dataclasses import dataclass
from typing import Optional

import httpx
import numpy as np

from ai.mlx_queue import (
    DroppedDraftError,
    PRIORITY_PRELOAD,
    PRIORITY_STT_DRAFT,
    PRIORITY_STT_FINAL,
    mlx_gpu_queue,
)
from ai.model_progress import download_hf_repo_with_progress
from models import AIConfig, RoutingMode

logger = logging.getLogger("intercom.stt")

KNOWN_HALLUCINATIONS = {
    "thank you",
    "thank you.",
    "thanks for watching",
    "thanks for watching.",
    "thank you for watching",
    "thank you for watching.",
    "you",
    "bye",
    "bye.",
    "subtitles by",
    "mbc 뉴스",
    "시청해주셔서 감사합니다",
    "시청해 주셔서 감사합니다",
    "구독과 좋아요",
    "영상을 시청해 주셔서 감사합니다",
}


def filter_whisper_hallucination(text: str) -> str:
    """Rejects Whisper silence hallucinations and infinite phrase-repetition loops."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    low = cleaned.lower().strip(".,!?~ ")
    if low in KNOWN_HALLUCINATIONS:
        return ""

    # Detect repeating phrase/n-gram loops (e.g. "I'm not all in the world, I'm not all in the world, ...")
    # 1) Comma/sentence clause repetition
    clauses = [c.strip().lower() for c in re.split(r"[,.;!?]+", cleaned) if c.strip()]
    if len(clauses) >= 4:
        counts: dict[str, int] = {}
        for c in clauses:
            counts[c] = counts.get(c, 0) + 1
        top = max(counts.values())
        if top >= 3 and (top / len(clauses)) >= 0.45:
            logger.info("Dropped Whisper repetition loop (%d/%d clauses): %s", top, len(clauses), cleaned[:60])
            return ""

    # 2) Word n-gram repetition (2..6 word window repeated >= 3 times consecutively)
    words = re.findall(r"[\w']+", low)
    if len(words) >= 10:
        for n in range(2, 7):
            ngrams = [" ".join(words[i : i + n]) for i in range(len(words) - n + 1)]
            counts_n: dict[str, int] = {}
            for ng in ngrams:
                counts_n[ng] = counts_n.get(ng, 0) + 1
            max_rep = max(counts_n.values(), default=0)
            if max_rep >= 4 and (max_rep * n) / len(words) >= 0.5:
                logger.info("Dropped Whisper n-gram hallucination loop: %s", cleaned[:60])
                return ""
    return cleaned


@dataclass
class STTResult:
    text: str
    detected_lang: str
    engine: str
    latency_ms: int
    fallback_triggered: bool = False


def pcm_to_wav_bytes(pcm: np.ndarray, sample_rate: int = 16000) -> bytes:
    pcm16 = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class LocalMLXWhisperSTT:
    """Built-in Apple Silicon (M4 48GB) on-device Whisper via mlx-whisper."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = "idle"  # idle | loading | ready | error
        self.loaded_model: Optional[str] = None
        self.last_error: Optional[str] = None
        self.progress: int = 0
        self.message: str = ""
        self._on_progress = None

    def set_progress_listener(self, cb) -> None:
        self._on_progress = cb

    def _update_progress(self, pct: int, msg: str) -> None:
        self.progress = max(0, min(100, int(pct)))
        self.message = msg
        if self._on_progress:
            try:
                self._on_progress()
            except Exception:
                pass

    def preload(self, model_name: str) -> dict:
        with self._lock:
            self.status = "loading"
            self.last_error = None
            self._update_progress(2, f"STT 모델 확인 중 ({model_name.split('/')[-1]})...")
            try:
                import mlx_whisper

                download_hf_repo_with_progress(model_name, on_progress=self._update_progress)
                self._update_progress(92, "Metal GPU 워밍업 중...")
                # Warm up with 0.5s silence so Metal kernels compile
                silence = np.zeros(8000, dtype=np.float32)
                mlx_whisper.transcribe(silence, path_or_hf_repo=model_name, condition_on_previous_text=False)
                self.loaded_model = model_name
                self.status = "ready"
                self._update_progress(100, f"준비 완료 ({model_name.split('/')[-1]})")
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                self._update_progress(0, f"로드 실패: {exc}")
                logger.error("Failed to preload mlx-whisper (%s): %s", model_name, exc)
        return self.info()

    def transcribe_sync(
        self,
        pcm: np.ndarray,
        model_name: str,
        language: str = "auto",
        initial_prompt: str = "",
    ) -> STTResult:
        t0 = time.perf_counter()
        # Reject near-silent clips before touching Whisper
        clip_rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)) + 1e-9) if pcm.size else 0.0
        if clip_rms < 0.008:
            return STTResult(text="", detected_lang=language if language != "auto" else "en", engine="local:mlx-whisper", latency_ms=0)

        with self._lock:
            try:
                import mlx_whisper

                self.status = "loading" if self.loaded_model != model_name else "ready"
                kwargs: dict = {
                    "path_or_hf_repo": model_name,
                    "condition_on_previous_text": False,
                    "temperature": (0.0, 0.2, 0.4),
                    "compression_ratio_threshold": 2.0,
                    "logprob_threshold": -0.8,
                    "no_speech_threshold": 0.5,
                }
                if language and language != "auto":
                    kwargs["language"] = language
                if initial_prompt:
                    kwargs["initial_prompt"] = initial_prompt

                out = mlx_whisper.transcribe(pcm.astype(np.float32, copy=False), **kwargs)
                self.loaded_model = model_name
                self.status = "ready"
                self.last_error = None

                # Segment-level anti-hallucination filtering
                segments = out.get("segments") or []
                if segments:
                    kept: list[str] = []
                    for seg in segments:
                        no_sp = float(seg.get("no_speech_prob", 0.0) or 0.0)
                        comp = float(seg.get("compression_ratio", 1.0) or 1.0)
                        logp = float(seg.get("avg_logprob", 0.0) or 0.0)
                        if no_sp > 0.55 or comp > 2.1 or logp < -1.0:
                            continue
                        seg_txt = (seg.get("text") or "").strip()
                        if seg_txt:
                            kept.append(seg_txt)
                    raw_text = " ".join(kept).strip()
                else:
                    raw_text = (out.get("text") or "").strip()

                text = filter_whisper_hallucination(raw_text)
                det_lang = out.get("language") or (language if language != "auto" else "en")
                ms = int((time.perf_counter() - t0) * 1000)
                return STTResult(text=text, detected_lang=det_lang, engine="local:mlx-whisper", latency_ms=ms)
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                logger.error("mlx-whisper error: %s", exc)
                raise

    def info(self) -> dict:
        return {
            "status": self.status,
            "loaded_model": self.loaded_model,
            "progress": self.progress,
            "message": self.message,
            "error": self.last_error,
        }


def _map_faster_whisper_model(model_name: str) -> str:
    """Maps Apple MLX repo names (e.g. mlx-community/whisper-large-v3-turbo) to faster-whisper model names."""
    override = os.environ.get("COMMSHUB_WHISPER_MODEL", "").strip()
    if override:
        return override
    low = (model_name or "").lower()
    if "large-v3-turbo" in low or "turbo" in low:
        return "large-v3-turbo"
    if "large-v3" in low:
        return "large-v3"
    if "medium" in low:
        return "medium"
    if "small" in low:
        return "small"
    if "base" in low:
        return "base"
    if "tiny" in low:
        return "tiny"
    return model_name or "large-v3-turbo"


FASTER_WHISPER_HF_REPOS = {
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "large-v3": "Systran/faster-whisper-large-v3",
    "medium": "Systran/faster-whisper-medium",
    "small": "Systran/faster-whisper-small",
    "base": "Systran/faster-whisper-base",
    "tiny": "Systran/faster-whisper-tiny",
}


class LocalFasterWhisperSTT:
    """Cross-platform (Windows / Linux / Intel Mac) on-device Whisper via faster-whisper (CUDA or CPU)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = "idle"
        self.loaded_model: Optional[str] = None
        self.last_error: Optional[str] = None
        self.progress: int = 0
        self.message: str = ""
        self._on_progress = None
        self._model = None
        self._device: str = "auto"

    def set_progress_listener(self, cb) -> None:
        self._on_progress = cb

    def _update_progress(self, pct: int, msg: str) -> None:
        self.progress = max(0, min(100, int(pct)))
        self.message = msg
        if self._on_progress:
            try:
                self._on_progress()
            except Exception:
                pass

    def _ensure_model(self, model_name: str) -> None:
        mapped = _map_faster_whisper_model(model_name)
        if self._model is not None and self.loaded_model == mapped:
            return
        from faster_whisper import WhisperModel

        repo_id = FASTER_WHISPER_HF_REPOS.get(mapped)
        model_source = mapped
        if repo_id:
            try:
                local_dir = download_hf_repo_with_progress(repo_id, on_progress=self._update_progress)
                if local_dir:
                    model_source = local_dir
            except Exception as dl_exc:
                logger.debug("HF progress pre-download fallback (%s): %s", repo_id, dl_exc)

        device = os.environ.get("COMMSHUB_WHISPER_DEVICE", "auto").strip() or "auto"
        compute_type = os.environ.get("COMMSHUB_WHISPER_COMPUTE", "").strip()
        if not compute_type:
            if device == "cuda":
                compute_type = "float16"
            elif device == "cpu":
                compute_type = "int8"
            else:
                try:
                    import ctranslate2

                    if ctranslate2.get_cuda_device_count() > 0:
                        device = "cuda"
                        compute_type = "float16"
                    else:
                        device = "cpu"
                        compute_type = "int8"
                except Exception:
                    device = "cpu"
                    compute_type = "int8"
        if device == "cuda":
            try:
                self._update_progress(92, f"CUDA GPU 로드 및 테스트 중 ({mapped})...")
                model = WhisperModel(model_source, device="cuda", compute_type=compute_type)
                # Probe actual CUDA/cuBLAS execution with 0.5s silence (catches missing cublas64_12.dll immediately)
                segs, _ = model.transcribe(np.zeros(8000, dtype=np.float32), beam_size=1, vad_filter=False)
                for _ in segs:
                    break
                self._model = model
                self.loaded_model = mapped
                self._device = f"cuda:{compute_type}"
                logger.info("faster-whisper loaded on CUDA (%s, %s)", mapped, compute_type)
                return
            except Exception as cuda_exc:
                logger.warning(
                    "faster-whisper CUDA unavailable (%s); falling back to CPU int8",
                    cuda_exc,
                )
                device = "cpu"
                compute_type = "int8"

        self._update_progress(94, f"CPU(int8) 모델 로드 중 ({mapped})...")
        self._model = WhisperModel(model_source, device=device, compute_type=compute_type)
        self.loaded_model = mapped
        self._device = f"{device}:{compute_type}"
        logger.info("faster-whisper loaded on %s (%s)", self._device, mapped)

    def preload(self, model_name: str) -> dict:
        with self._lock:
            self.status = "loading"
            self.last_error = None
            mapped = _map_faster_whisper_model(model_name)
            self._update_progress(2, f"STT 모델 확인 중 ({mapped})...")
            try:
                self._ensure_model(model_name)
                self.status = "ready"
                self._update_progress(100, f"준비 완료 ({mapped} · {self._device})")
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                self._update_progress(0, f"로드 실패: {exc}")
                logger.error("Failed to preload faster-whisper (%s): %s", model_name, exc)
        return self.info()

    def transcribe_sync(
        self,
        pcm: np.ndarray,
        model_name: str,
        language: str = "auto",
        initial_prompt: str = "",
    ) -> STTResult:
        t0 = time.perf_counter()
        clip_rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)) + 1e-9) if pcm.size else 0.0
        if clip_rms < 0.008:
            return STTResult(
                text="",
                detected_lang=language if language != "auto" else "en",
                engine="local:faster-whisper",
                latency_ms=0,
            )

        with self._lock:
            try:
                self.status = "loading" if self._model is None else "ready"
                self._ensure_model(model_name)
                self.status = "ready"
                self.last_error = None

                kwargs: dict = {
                    "beam_size": 1,
                    "condition_on_previous_text": False,
                    "vad_filter": False,
                    "compression_ratio_threshold": 2.0,
                    "log_prob_threshold": -0.8,
                    "no_speech_threshold": 0.5,
                }
                if language and language != "auto":
                    kwargs["language"] = language
                if initial_prompt:
                    kwargs["initial_prompt"] = initial_prompt

                try:
                    segments, info = self._model.transcribe(pcm.astype(np.float32, copy=False), **kwargs)
                    seg_list = list(segments)
                except Exception as run_exc:
                    err_low = str(run_exc).lower()
                    if self._device.startswith("cuda") and any(k in err_low for k in ("cublas", "cudnn", "cuda")):
                        logger.warning("CUDA runtime error during transcribe (%s); switching to CPU int8", run_exc)
                        from faster_whisper import WhisperModel

                        mapped = _map_faster_whisper_model(model_name)
                        self._model = WhisperModel(mapped, device="cpu", compute_type="int8")
                        self.loaded_model = mapped
                        self._device = "cpu:int8"
                        segments, info = self._model.transcribe(pcm.astype(np.float32, copy=False), **kwargs)
                        seg_list = list(segments)
                    else:
                        raise

                kept: list[str] = []
                for seg in seg_list:
                    if getattr(seg, "no_speech_prob", 0.0) > 0.55 or getattr(seg, "compression_ratio", 1.0) > 2.1:
                        continue
                    if getattr(seg, "avg_logprob", 0.0) < -1.0:
                        continue
                    seg_txt = (seg.text or "").strip()
                    if seg_txt:
                        kept.append(seg_txt)
                raw_text = " ".join(kept).strip()
                text = filter_whisper_hallucination(raw_text)
                det_lang = getattr(info, "language", None) or (language if language != "auto" else "en")
                ms = int((time.perf_counter() - t0) * 1000)
                return STTResult(text=text, detected_lang=det_lang, engine=f"local:faster-whisper({self._device})", latency_ms=ms)
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                logger.error("faster-whisper error: %s", exc)
                raise

    def info(self) -> dict:
        return {
            "status": self.status,
            "loaded_model": self.loaded_model,
            "backend": f"faster-whisper ({self._device})",
            "progress": self.progress,
            "message": self.message,
            "error": self.last_error,
        }


def _create_local_stt():
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return LocalMLXWhisperSTT()
    return LocalFasterWhisperSTT()


class HybridSTTRouter:
    """
    Routes STT between Cloud providers (Deepgram / OpenAI / Gemini) and Local On-Device Whisper
    (mlx-whisper on Apple Silicon, faster-whisper CUDA/CPU on Windows/Linux).
    """

    def __init__(self) -> None:
        self.local = _create_local_stt()
        self._http = httpx.AsyncClient(timeout=10.0)
        self.online_healthy: bool = True
        self.last_cloud_error: Optional[str] = None

    async def close(self) -> None:
        await self._http.aclose()

    async def preload_async(self, model_name: str) -> dict:
        return await mlx_gpu_queue.submit(PRIORITY_PRELOAD, "stt_preload", self.local.preload, model_name)

    async def transcribe(
        self,
        pcm: np.ndarray,
        sample_rate: int,
        ai_cfg: AIConfig,
        language: str = "auto",
        initial_prompt: str = "",
        is_final: bool = True,
    ) -> STTResult:
        use_cloud = (
            ai_cfg.routing_mode in (RoutingMode.ONLINE_FIRST,)
            and ai_cfg.cloud_stt_provider != "none"
            and self._has_cloud_key(ai_cfg)
        )
        priority = PRIORITY_STT_FINAL if is_final else PRIORITY_STT_DRAFT
        label = "stt_final" if is_final else "stt_draft"

        if use_cloud:
            try:
                res = await asyncio.wait_for(
                    self._transcribe_cloud(pcm, sample_rate, ai_cfg, language, initial_prompt),
                    timeout=ai_cfg.fallback_timeout_sec,
                )
                self.online_healthy = True
                self.last_cloud_error = None
                return res
            except Exception as exc:
                self.online_healthy = False
                self.last_cloud_error = str(exc)
                logger.warning("Cloud STT failed (%s); falling back to local M4 mlx-whisper", exc)
                try:
                    local_res = await mlx_gpu_queue.submit(
                        priority,
                        label,
                        self.local.transcribe_sync,
                        pcm,
                        ai_cfg.local_stt_model,
                        language,
                        initial_prompt,
                        drop_if_busy=(not is_final),
                    )
                    local_res.fallback_triggered = True
                    return local_res
                except DroppedDraftError:
                    return STTResult(text="", detected_lang=language if language != "auto" else "en", engine="skipped:draft", latency_ms=0)

        # Built-in M4 local MLX-Whisper on shared priority GPU queue
        try:
            return await mlx_gpu_queue.submit(
                priority,
                label,
                self.local.transcribe_sync,
                pcm,
                ai_cfg.local_stt_model,
                language,
                initial_prompt,
                drop_if_busy=(not is_final),
            )
        except DroppedDraftError:
            return STTResult(text="", detected_lang=language if language != "auto" else "en", engine="skipped:draft", latency_ms=0)
        except Exception as local_exc:
            if (
                ai_cfg.routing_mode == RoutingMode.LOCAL_FIRST
                and ai_cfg.cloud_stt_provider != "none"
                and self._has_cloud_key(ai_cfg)
            ):
                logger.warning("Local M4 STT failed (%s); falling back to cloud %s", local_exc, ai_cfg.cloud_stt_provider)
                cloud_res = await asyncio.wait_for(
                    self._transcribe_cloud(pcm, sample_rate, ai_cfg, language, initial_prompt),
                    timeout=ai_cfg.fallback_timeout_sec,
                )
                cloud_res.fallback_triggered = True
                return cloud_res
            raise

    @staticmethod
    def _has_cloud_key(cfg: AIConfig) -> bool:
        if cfg.cloud_stt_provider == "openai":
            return bool(cfg.openai_api_key.strip())
        if cfg.cloud_stt_provider == "deepgram":
            return bool(cfg.deepgram_api_key.strip())
        if cfg.cloud_stt_provider == "gemini":
            return bool(cfg.gemini_api_key.strip())
        return False

    async def _transcribe_cloud(
        self,
        pcm: np.ndarray,
        sample_rate: int,
        cfg: AIConfig,
        language: str,
        initial_prompt: str,
    ) -> STTResult:
        t0 = time.perf_counter()
        wav_bytes = pcm_to_wav_bytes(pcm, sample_rate)

        if cfg.cloud_stt_provider == "deepgram":
            params = {
                "model": "nova-3",
                "smart_format": "true",
                "punctuate": "true",
            }
            if language and language != "auto":
                params["language"] = language
            else:
                params["detect_language"] = "true"
            r = await self._http.post(
                "https://api.deepgram.com/v1/listen",
                params=params,
                headers={
                    "Authorization": f"Token {cfg.deepgram_api_key.strip()}",
                    "Content-Type": "audio/wav",
                },
                content=wav_bytes,
            )
            r.raise_for_status()
            data = r.json()
            ch0 = data["results"]["channels"][0]
            alt0 = ch0["alternatives"][0]
            text = (alt0.get("transcript") or "").strip()
            det = ch0.get("detected_language") or (language if language != "auto" else "en")
            return STTResult(
                text=text,
                detected_lang=det,
                engine="cloud:deepgram-nova3",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        if cfg.cloud_stt_provider == "openai":
            files = {"file": ("utterance.wav", wav_bytes, "audio/wav")}
            form = {"model": "gpt-4o-mini-transcribe"}
            if language and language != "auto":
                form["language"] = language
            if initial_prompt:
                form["prompt"] = initial_prompt
            r = await self._http.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {cfg.openai_api_key.strip()}"},
                data=form,
                files=files,
            )
            r.raise_for_status()
            text = (r.json().get("text") or "").strip()
            return STTResult(
                text=text,
                detected_lang=language if language != "auto" else "en",
                engine="cloud:openai-stt",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        if cfg.cloud_stt_provider == "gemini":
            b64 = base64.b64encode(wav_bytes).decode("ascii")
            prompt = (
                "Transcribe this live broadcast intercom utterance verbatim. "
                "Output ONLY the spoken text without explanations. "
                f"{initial_prompt}"
            )
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={cfg.gemini_api_key.strip()}"
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {"inline_data": {"mime_type": "audio/wav", "data": b64}},
                        ]
                    }
                ]
            }
            r = await self._http.post(url, json=payload)
            r.raise_for_status()
            cands = r.json().get("candidates", [])
            text = cands[0]["content"]["parts"][0]["text"].strip() if cands else ""
            return STTResult(
                text=text,
                detected_lang=language if language != "auto" else "en",
                engine="cloud:gemini-flash",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        raise RuntimeError(f"Unsupported cloud STT provider: {cfg.cloud_stt_provider}")
