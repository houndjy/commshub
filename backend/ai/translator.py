from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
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

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_UNCLOSED_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)
_GEMMA4_THOUGHT_RE = re.compile(r"<\|channel>thought.*?<channel\|>", re.DOTALL | re.IGNORECASE)
_GEMMA4_THOUGHT_UNCLOSED_RE = re.compile(r"<\|channel>thought.*$", re.DOTALL | re.IGNORECASE)


def _is_translategemma(model_name: str) -> bool:
    return "translategemma" in (model_name or "").lower()


def _is_thinking_model(model_name: str) -> bool:
    low = (model_name or "").lower()
    return any(key in low for key in ("qwen3", "gemma-4", "gemma4"))


def _detect_source_lang(text: str, target_lang: str = "en") -> str:
    if re.search(r"[\uac00-\ud7a3\u3130-\u318f]", text):
        return "ko"
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    return "en" if target_lang != "en" else "ko"


def _strip_thinking_output(raw: str) -> str:
    cleaned = raw or ""
    cleaned = _THINK_TAG_RE.sub("", cleaned)
    cleaned = _THINK_UNCLOSED_RE.sub("", cleaned)
    cleaned = _GEMMA4_THOUGHT_RE.sub("", cleaned)
    cleaned = _GEMMA4_THOUGHT_UNCLOSED_RE.sub("", cleaned)
    return cleaned.strip().strip('"').strip()


def _build_mlx_prompt(
    tokenizer,
    text: str,
    target_lang: str,
    model_name: str,
    glossary_hint: str = "",
    source_lang: str = "",
) -> str:
    lang_label = LANG_NAMES.get(target_lang, target_lang)

    if _is_translategemma(model_name):
        src = (source_lang or "").strip().lower() or _detect_source_lang(text, target_lang)
        if hasattr(tokenizer, "apply_chat_template"):
            tg_messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "source_lang_code": src,
                            "target_lang_code": target_lang,
                            "text": text,
                        }
                    ],
                }
            ]
            try:
                return tokenizer.apply_chat_template(
                    tg_messages, tokenize=False, add_generation_prompt=True
                )
            except Exception:
                # Fallback if a community tokenizer uses standard text-only user content
                fallback_messages = [
                    {
                        "role": "user",
                        "content": f"Translate from {LANG_NAMES.get(src, src)} to {lang_label}:\n{text}",
                    }
                ]
                return tokenizer.apply_chat_template(
                    fallback_messages, tokenize=False, add_generation_prompt=True
                )
        return f"Translate from {LANG_NAMES.get(src, src)} to {lang_label}:\n{text}\n"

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
    if hasattr(tokenizer, "apply_chat_template"):
        if _is_thinking_model(model_name):
            try:
                return tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                    enable_thinking=False,
                )
            except TypeError:
                pass
        return tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
    return f"{sys_prompt}\n\nInput: {text}\nTranslation:"


@dataclass
class TranslationResult:
    text: str
    engine: str
    latency_ms: int
    fallback_triggered: bool = False


class LocalMLXTranslator:
    """Built-in Apple Silicon on-device broadcast translator via mlx-lm."""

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
        source_lang: str = "",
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

            prompt = _build_mlx_prompt(
                self._tokenizer,
                text=text,
                target_lang=target_lang,
                model_name=model_name,
                glossary_hint=glossary_hint,
                source_lang=source_lang,
            )

            out = generate(
                self._model,
                self._tokenizer,
                prompt=prompt,
                max_tokens=160,
                verbose=False,
            )
            cleaned = _strip_thinking_output(out)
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
    if "/" not in (model_name or "") and ":" in (model_name or ""):
        return model_name
    low = (model_name or "").lower()
    if "translategemma" in low:
        if "27b" in low:
            return "translategemma:27b"
        if "12b" in low:
            return "translategemma:12b"
        return "translategemma:4b"
    if "gemma-4" in low or "gemma4" in low:
        if "31b" in low:
            return "gemma4:31b"
        if "26b" in low:
            return "gemma4:26b"
        if "12b" in low:
            return "gemma4:12b"
        if "e2b" in low:
            return "gemma4:e2b"
        return "gemma4:e4b"
    if "qwen3.5" in low or "qwen3_5" in low:
        if "27b" in low:
            return "qwen3.5:27b"
        if "9b" in low:
            return "qwen3.5:9b"
        if "2b" in low:
            return "qwen3.5:2b"
        return "qwen3.5:4b"
    if "qwen3" in low:
        if "8b" in low:
            return "qwen3:8b"
        return "qwen3:4b"
    # Legacy Qwen2.5 compatibility
    if "qwen2.5" in low:
        if "7b" in low:
            return "qwen2.5:7b"
        if "1.5b" in low:
            return "qwen2.5:1.5b"
        return "qwen2.5:3b"
    return "qwen3.5:4b"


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
        source_lang: str = "",
    ) -> TranslationResult:
        t0 = time.perf_counter()
        mapped = _map_ollama_model(model_name)
        lang_label = LANG_NAMES.get(target_lang, target_lang)

        if _is_translategemma(mapped):
            src = (source_lang or "").strip().lower() or _detect_source_lang(text, target_lang)
            messages = [
                {
                    "role": "user",
                    "content": f"Translate from {LANG_NAMES.get(src, src)} to {lang_label}:\n{text}",
                }
            ]
        else:
            sys_prompt = (
                f"You are a real-time live broadcast intercom translator. "
                f"Translate the user's intercom line concisely and naturally into {lang_label}. "
                f"Keep technical broadcast terms accurate. "
                f"Output ONLY the translated text without quotes or commentary."
            )
            if glossary_hint:
                sys_prompt += f" Key terms: {glossary_hint}"
            messages = [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": text},
            ]

        payload: dict = {
            "model": mapped,
            "stream": False,
            "options": {"temperature": 0.1, "num_predict": 160},
            "messages": messages,
        }
        if _is_thinking_model(mapped):
            payload["think"] = False

        with self._lock:
            r = httpx.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=12.0,
            )
            r.raise_for_status()
            raw_out = r.json().get("message", {}).get("content") or ""
            out = _strip_thinking_output(raw_out)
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
                source_lang=source_lang,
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
        source_lang: str = "",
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
                            source_lang,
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
                    source_lang,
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
