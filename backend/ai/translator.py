from __future__ import annotations

import asyncio
import logging
import os
import platform
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from ai.mlx_queue import PRIORITY_PRELOAD, PRIORITY_TRANSLATION, mlx_gpu_queue
from ai.model_progress import download_hf_repo_with_progress
from models import AIConfig, RoutingMode

logger = logging.getLogger("intercom.translator")

LANG_NAMES = {
    "ko": "Korean",
    "en": "English",
    "ja": "Japanese",
    "zh": "Chinese (Simplified)",
    "es": "Spanish",
    "pt": "Portuguese",
}


@dataclass
class TranslationResult:
    text: str
    engine: str
    latency_ms: int
    fallback_triggered: bool = False


class LocalMLXTranslator:
    """Built-in Apple Silicon (M4 48GB) on-device broadcast translator via mlx-lm."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = "idle"  # idle | loading | ready | error
        self.loaded_model_name: Optional[str] = None
        self._model = None
        self._tokenizer = None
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
            if self.loaded_model_name == model_name and self._model is not None:
                self.status = "ready"
                self._update_progress(100, f"준비 완료 ({model_name.split('/')[-1]})")
                return self.info()
            self.status = "loading"
            self.last_error = None
            self._update_progress(2, f"번역 모델 확인 중 ({model_name.split('/')[-1]})...")
            try:
                from mlx_lm import load

                download_hf_repo_with_progress(model_name, on_progress=self._update_progress)
                self._update_progress(92, "Metal GPU 메모리 로드 중...")
                self._model, self._tokenizer = load(model_name)
                self.loaded_model_name = model_name
                self.status = "ready"
                self._update_progress(100, f"준비 완료 ({model_name.split('/')[-1]})")
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                self._update_progress(0, f"로드 실패: {exc}")
                logger.error("Failed to load mlx-lm (%s): %s", model_name, exc)
        return self.info()

    def translate_sync(
        self,
        text: str,
        target_lang: str,
        model_name: str,
        glossary_hint: str = "",
    ) -> TranslationResult:
        t0 = time.perf_counter()
        with self._lock:
            if self._model is None or self.loaded_model_name != model_name:
                self.status = "loading"
                from mlx_lm import load

                self._model, self._tokenizer = load(model_name)
                self.loaded_model_name = model_name
                self.status = "ready"

            from mlx_lm import generate

            lang_label = LANG_NAMES.get(target_lang, target_lang)
            sys_prompt = (
                f"You are a real-time live broadcast intercom translator. "
                f"Translate the user's intercom line concisely and naturally into {lang_label}. "
                f"Keep technical broadcast terms (Clear-Com, LAON, FOH, IFB, Cue, Standby, Cam, DiGiCo, QLab) accurate. "
                f"Output ONLY the translated text without quotes or commentary."
            )
            if glossary_hint:
                sys_prompt += f" Key terms: {glossary_hint}"

            messages = [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": text},
            ]
            if hasattr(self._tokenizer, "apply_chat_template"):
                prompt = self._tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True
                )
            else:
                prompt = f"{sys_prompt}\n\nInput: {text}\nTranslation:"

            out = generate(
                self._model,
                self._tokenizer,
                prompt=prompt,
                max_tokens=160,
                verbose=False,
            )
            cleaned = out.strip().strip('"').strip()
            ms = int((time.perf_counter() - t0) * 1000)
            return TranslationResult(text=cleaned, engine="local:mlx-lm", latency_ms=ms)

    def info(self) -> dict:
        return {
            "status": self.status,
            "loaded_model": self.loaded_model_name,
            "progress": self.progress,
            "message": self.message,
            "error": self.last_error,
        }


def _map_ollama_model(model_name: str) -> str:
    override = os.environ.get("COMMSHUB_OLLAMA_MODEL", "").strip()
    if override:
        return override
    low = (model_name or "").lower()
    if "7b" in low:
        return "qwen2.5:7b"
    if "3b" in low:
        return "qwen2.5:3b"
    if "1.5b" in low:
        return "qwen2.5:1.5b"
    if "/" not in (model_name or "") and ":" in (model_name or ""):
        return model_name
    return "qwen2.5:3b"


class LocalOllamaTranslator:
    """Cross-platform (Windows / Linux / Intel Mac) local LLM translator via Ollama HTTP API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = "idle"
        self.loaded_model_name: Optional[str] = None
        self.last_error: Optional[str] = None
        self.progress: int = 0
        self.message: str = ""
        self._on_progress = None
        self.base_url: str = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")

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
        mapped = _map_ollama_model(model_name)
        with self._lock:
            self.status = "loading"
            self.last_error = None
            self._update_progress(35, f"Ollama 연결 확인 중 ({mapped})...")
            try:
                r = httpx.get(f"{self.base_url}/api/tags", timeout=3.0)
                r.raise_for_status()
                models = [m.get("name", "") for m in r.json().get("models", [])]
                if any(m == mapped or m.startswith(mapped.split(":")[0]) for m in models):
                    self.loaded_model_name = mapped
                    self.status = "ready"
                    self._update_progress(100, f"준비 완료 (Ollama · {mapped})")
                else:
                    self.status = "error"
                    self.last_error = f"Ollama 실행 중이나 모델 '{mapped}' 없음 (ollama pull {mapped})"
                    self._update_progress(0, self.last_error)
            except Exception as exc:
                self.status = "error"
                self.last_error = f"Ollama 미실행 ({self.base_url}): {exc}"
                self._update_progress(0, "Ollama 미실행")
                logger.info("Local Ollama not available: %s", exc)
        return self.info()

    def translate_sync(
        self,
        text: str,
        target_lang: str,
        model_name: str,
        glossary_hint: str = "",
    ) -> TranslationResult:
        t0 = time.perf_counter()
        mapped = _map_ollama_model(model_name)
        lang_label = LANG_NAMES.get(target_lang, target_lang)
        sys_prompt = (
            f"You are a real-time live broadcast intercom translator. "
            f"Translate the user's intercom line concisely and naturally into {lang_label}. "
            f"Keep technical broadcast terms accurate. "
            f"Output ONLY the translated text without quotes or commentary."
        )
        if glossary_hint:
            sys_prompt += f" Key terms: {glossary_hint}"

        with self._lock:
            r = httpx.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": mapped,
                    "stream": False,
                    "options": {"temperature": 0.1, "num_predict": 160},
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": text},
                    ],
                },
                timeout=12.0,
            )
            r.raise_for_status()
            out = (r.json().get("message", {}).get("content") or "").strip().strip('"').strip()
            self.loaded_model_name = mapped
            self.status = "ready"
            self.last_error = None
            ms = int((time.perf_counter() - t0) * 1000)
            return TranslationResult(text=out, engine=f"local:ollama({mapped})", latency_ms=ms)

    def info(self) -> dict:
        return {
            "status": self.status,
            "loaded_model": self.loaded_model_name,
            "backend": "ollama",
            "progress": self.progress,
            "message": self.message,
            "error": self.last_error,
        }


def _create_local_translator():
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return LocalMLXTranslator()
    return LocalOllamaTranslator()


class HybridTranslationRouter:
    """
    Translates intercom lines using Cloud (Gemini / OpenAI / DeepL) when online & configured,
    automatically falling back to local LLM (MLX-LM on Apple Silicon, Ollama on Windows/Linux).
    """

    def __init__(self) -> None:
        self.local = _create_local_translator()
        self._http = httpx.AsyncClient(timeout=8.0)
        self.online_healthy: bool = True
        self.last_cloud_error: Optional[str] = None

    async def close(self) -> None:
        await self._http.aclose()

    async def translate_multi(
        self,
        text: str,
        source_lang: str,
        target_langs: list[str],
        ai_cfg: AIConfig,
        glossary_hint: str = "",
        allow_lazy_local_load: bool = True,
    ) -> tuple[dict[str, str], str]:
        """Translate text into each requested target language (skipping source_lang)."""
        if not text.strip():
            return {}, "none"
        results: dict[str, str] = {}
        engine_used = "none"

        for tgt in target_langs:
            if not tgt or tgt == source_lang:
                continue
            res = await self.translate_one(
                text=text,
                target_lang=tgt,
                ai_cfg=ai_cfg,
                glossary_hint=glossary_hint,
                allow_lazy_local_load=allow_lazy_local_load,
            )
            if res is not None and res.text:
                results[tgt] = res.text
                engine_used = res.engine
        return results, engine_used

    async def preload_async(self, model_name: str) -> dict:
        return await mlx_gpu_queue.submit(PRIORITY_PRELOAD, "llm_preload", self.local.preload, model_name)

    async def translate_one(
        self,
        text: str,
        target_lang: str,
        ai_cfg: AIConfig,
        glossary_hint: str = "",
        allow_lazy_local_load: bool = True,
    ) -> Optional[TranslationResult]:
        use_cloud = (
            ai_cfg.routing_mode in (RoutingMode.ONLINE_FIRST,)
            and ai_cfg.cloud_translator_provider != "none"
            and self._has_cloud_key(ai_cfg)
        )

        if use_cloud:
            try:
                res = await asyncio.wait_for(
                    self._translate_cloud(text, target_lang, ai_cfg, glossary_hint),
                    timeout=ai_cfg.fallback_timeout_sec,
                )
                self.online_healthy = True
                self.last_cloud_error = None
                return res
            except Exception as exc:
                self.online_healthy = False
                self.last_cloud_error = str(exc)
                logger.warning("Cloud translation failed (%s); falling back to local M4 mlx-lm", exc)
                if self.local.status == "ready" or allow_lazy_local_load:
                    try:
                        local_res = await mlx_gpu_queue.submit(
                            PRIORITY_TRANSLATION,
                            f"translate:{target_lang}",
                            self.local.translate_sync,
                            text,
                            target_lang,
                            ai_cfg.local_llm_model,
                            glossary_hint,
                        )
                        local_res.fallback_triggered = True
                        return local_res
                    except Exception:
                        return None
                return None

        # Built-in M4 local MLX-LM — strictly lower priority than STT on shared GPU queue
        if self.local.status == "ready" or allow_lazy_local_load:
            try:
                return await mlx_gpu_queue.submit(
                    PRIORITY_TRANSLATION,
                    f"translate:{target_lang}",
                    self.local.translate_sync,
                    text,
                    target_lang,
                    ai_cfg.local_llm_model,
                    glossary_hint,
                )
            except Exception as exc:
                logger.warning("Local MLX translation skipped/failed: %s", exc)
                if (
                    ai_cfg.routing_mode == RoutingMode.LOCAL_FIRST
                    and ai_cfg.cloud_translator_provider != "none"
                    and self._has_cloud_key(ai_cfg)
                ):
                    try:
                        cloud_res = await asyncio.wait_for(
                            self._translate_cloud(text, target_lang, ai_cfg, glossary_hint),
                            timeout=ai_cfg.fallback_timeout_sec,
                        )
                        cloud_res.fallback_triggered = True
                        return cloud_res
                    except Exception as c_exc:
                        logger.warning("Cloud fallback translation also failed: %s", c_exc)
                return None

        # If local model isn't ready yet in LOCAL_FIRST mode, allow cloud fallback
        if (
            ai_cfg.routing_mode == RoutingMode.LOCAL_FIRST
            and ai_cfg.cloud_translator_provider != "none"
            and self._has_cloud_key(ai_cfg)
        ):
            try:
                cloud_res = await asyncio.wait_for(
                    self._translate_cloud(text, target_lang, ai_cfg, glossary_hint),
                    timeout=ai_cfg.fallback_timeout_sec,
                )
                cloud_res.fallback_triggered = True
                return cloud_res
            except Exception as c_exc:
                logger.warning("Cloud fallback translation failed: %s", c_exc)
        return None

    @staticmethod
    def _has_cloud_key(cfg: AIConfig) -> bool:
        if cfg.cloud_translator_provider == "gemini":
            return bool(cfg.gemini_api_key.strip())
        if cfg.cloud_translator_provider == "openai":
            return bool(cfg.openai_api_key.strip())
        if cfg.cloud_translator_provider == "deepl":
            return bool(cfg.deepl_api_key.strip())
        return False

    async def _translate_cloud(
        self, text: str, target_lang: str, cfg: AIConfig, glossary_hint: str
    ) -> TranslationResult:
        t0 = time.perf_counter()
        lang_label = LANG_NAMES.get(target_lang, target_lang)

        if cfg.cloud_translator_provider == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={cfg.gemini_api_key.strip()}"
            prompt = (
                f"Translate this live broadcast intercom message concisely into {lang_label}. "
                f"Keep technical terms accurate ({glossary_hint}). Output ONLY the translation.\n\n{text}"
            )
            r = await self._http.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
            r.raise_for_status()
            out = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            return TranslationResult(
                text=out,
                engine="cloud:gemini-flash",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        if cfg.cloud_translator_provider == "openai":
            r = await self._http.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {cfg.openai_api_key.strip()}"},
                json={
                    "model": "gpt-4o-mini",
                    "temperature": 0.1,
                    "messages": [
                        {
                            "role": "system",
                            "content": f"Translate broadcast intercom lines concisely into {lang_label}. Output ONLY the translation. Terms: {glossary_hint}",
                        },
                        {"role": "user", "content": text},
                    ],
                },
            )
            r.raise_for_status()
            out = r.json()["choices"][0]["message"]["content"].strip()
            return TranslationResult(
                text=out,
                engine="cloud:openai-4o-mini",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        if cfg.cloud_translator_provider == "deepl":
            key = cfg.deepl_api_key.strip()
            base = "https://api-free.deepl.com" if key.endswith(":fx") else "https://api.deepl.com"
            r = await self._http.post(
                f"{base}/v2/translate",
                headers={"Authorization": f"DeepL-Auth-Key {key}"},
                json={"text": [text], "target_lang": target_lang.upper()},
            )
            r.raise_for_status()
            out = r.json()["translations"][0]["text"].strip()
            return TranslationResult(
                text=out,
                engine="cloud:deepl",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        raise RuntimeError(f"Unsupported cloud translator: {cfg.cloud_translator_provider}")
