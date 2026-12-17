from __future__ import annotations

import asyncio
import logging
import platform
import secrets
import sys
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ai.glossary import GlossaryEngine
from ai.mlx_queue import mlx_gpu_queue
from ai.stt_engine import HybridSTTRouter
from ai.translator import HybridTranslationRouter
from audio.capture import AudioCaptureManager, UtterancePacket, list_audio_devices
from audio.ring_buffer import RAMRingBufferStore
from automation.cue_engine import CueAutomationEngine
from automation.midi_bridge import MIDIBridge
from automation.osc_bridge import OSCBridge
from config_manager import ConfigManager, OPERATOR_MIC_CHANNEL_ID
from mdns import MDNSAdvertiser, get_lan_ip
from models import AppConfig, ChannelConfig, Direction, MIDITarget, OSCTarget, TimelineEvent, new_id
from simulator import BroadcastSimulator
from storage.session_store import SessionStore
from tunnel import CloudflareTunnelManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("intercom.hub")

if getattr(sys, "frozen", False):
    _BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    ROOT_DIR = Path(sys.executable).resolve().parent
    FRONTEND_DIST = _BUNDLE_ROOT / "frontend" / "dist"
else:
    ROOT_DIR = Path(__file__).resolve().parent.parent
    FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"


def _default_host_operator_name() -> str:
    if sys.platform == "win32":
        return "Win-Operator"
    if sys.platform == "darwin":
        return "Mac-Operator"
    return "Host-Operator"


def _host_os_info() -> dict[str, str]:
    if sys.platform == "darwin":
        os_key, label = "macos", "Mac"
    elif sys.platform == "win32":
        os_key, label = "windows", "Windows"
    else:
        os_key, label = "linux", "Linux"
    local_engine = "mlx" if (sys.platform == "darwin" and platform.machine() == "arm64") else "faster-whisper"
    return {"host_os": os_key, "host_label": label, "local_ai_engine": local_engine}


def current_timecode() -> str:
    now = datetime.now()
    frame = int((now.microsecond / 1_000_000.0) * 30)
    return now.strftime("%H:%M:%S") + f":{frame:02d}"


class ConnectionManager:
    """Manages all connected LAN clients (Mac, Windows browsers, iPads, OBS Overlays)."""

    def __init__(self) -> None:
        self._clients: dict[str, dict[str, Any]] = {}  # client_id -> {ws, name, role, mode, ip}

    async def connect(self, ws: WebSocket, name: str, role: str, mode: str) -> tuple[str, bool, str]:
        await ws.accept()
        cid = new_id("cli")
        raw_host = ws.client.host if ws.client else "unknown"
        cf_ip = ws.headers.get("cf-connecting-ip")
        xff = ws.headers.get("x-forwarded-for")
        proxied = bool(cf_ip or xff or ws.headers.get("cf-ray"))
        client_host = (cf_ip or (xff.split(",")[0].strip() if xff else "") or raw_host)
        is_local = (not proxied) and raw_host in ("127.0.0.1", "::1", "localhost")
        default_local_name = "Win-Operator" if sys.platform == "win32" else "Mac-Operator"
        default_name = default_local_name if is_local else f"Crew-{client_host.split('.')[-1]}"
        self._clients[cid] = {
            "id": cid,
            "ws": ws,
            "name": name or default_name,
            "role": role or ("Host" if is_local else "Viewer"),
            "mode": mode or "dashboard",
            "ip": client_host,
            "is_local": is_local,
            "connected_ms": int(time.time() * 1000),
        }
        return cid, is_local, client_host

    def disconnect(self, cid: str) -> None:
        self._clients.pop(cid, None)

    def update_profile(self, cid: str, name: Optional[str] = None, role: Optional[str] = None) -> None:
        info = self._clients.get(cid)
        if info:
            if name:
                info["name"] = name
            if role:
                info["role"] = role

    def list_viewers(self) -> list[dict[str, Any]]:
        return [
            {
                "id": v["id"],
                "name": v["name"],
                "role": v["role"],
                "mode": v["mode"],
                "ip": v["ip"],
                "is_local": v.get("is_local", False),
                "connected_ms": v["connected_ms"],
            }
            for v in self._clients.values()
        ]

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[str] = []
        for cid, info in list(self._clients.items()):
            try:
                await info["ws"].send_json(message)
            except Exception:
                dead.append(cid)
        for cid in dead:
            self._clients.pop(cid, None)

    async def send_to_names(self, names: set[str], message: dict[str, Any]) -> None:
        """Deliver a private 1:1 DM only to sockets matching sender or recipient names."""
        dead: list[str] = []
        for cid, info in list(self._clients.items()):
            if info.get("mode") == "overlay":
                continue
            if info.get("name") in names:
                try:
                    await info["ws"].send_json(message)
                except Exception:
                    dead.append(cid)
        for cid in dead:
            self._clients.pop(cid, None)

    async def broadcast_config(self, full_cfg: dict[str, Any], safe_cfg: dict[str, Any]) -> None:
        """Send full config only to localhost/authenticated operators, sanitized config to LAN viewers."""
        dead: list[str] = []
        for cid, info in list(self._clients.items()):
            try:
                payload = full_cfg if info.get("is_local") or info.get("is_operator") else safe_cfg
                await info["ws"].send_json({"type": "config_updated", "data": payload})
            except Exception:
                dead.append(cid)
        for cid in dead:
            self._clients.pop(cid, None)

    async def broadcast_status(self, op_status: dict[str, Any], viewer_status: dict[str, Any]) -> None:
        """Send network/tunnel URLs only to operators; send masked status to viewers."""
        dead: list[str] = []
        for cid, info in list(self._clients.items()):
            try:
                payload = op_status if info.get("is_local") or info.get("is_operator") else viewer_status
                await info["ws"].send_json({"type": "status", "data": payload})
            except Exception:
                dead.append(cid)
        for cid in dead:
            self._clients.pop(cid, None)

    def mark_operator(self, cid: str, is_op: bool) -> None:
        if cid in self._clients:
            self._clients[cid]["is_operator"] = is_op


class IntercomHubRuntime:
    def __init__(self) -> None:
        self.cfg_mgr = ConfigManager()
        self.store = SessionStore()
        self.ring_buffer = RAMRingBufferStore(
            sample_rate=self.cfg_mgr.config.audio.sample_rate,
            max_seconds=self.cfg_mgr.config.audio.ram_replay_seconds,
        )
        self.ring_buffer.set_enabled(self.cfg_mgr.config.audio.ram_replay_enabled)
        self.stt = HybridSTTRouter()
        self.translator = HybridTranslationRouter()
        self.cue_engine = CueAutomationEngine()
        self.osc = OSCBridge(on_inbound=self.handle_inbound_osc)
        self.midi = MIDIBridge()
        self.mdns = MDNSAdvertiser()
        self.tunnel = CloudflareTunnelManager(on_change=self._broadcast_status)
        self.ws_mgr = ConnectionManager()
        self.audio = AudioCaptureManager(
            get_config=lambda: self.cfg_mgr.config,
            ring_buffer=self.ring_buffer,
            on_utterance=self.handle_utterance,
            on_meters=self.handle_meters,
        )
        self.simulator = BroadcastSimulator(
            get_config=lambda: self.cfg_mgr.config,
            ring_buffer=self.ring_buffer,
            on_simulated_line=self.handle_simulated_line,
            on_meters=self.handle_meters,
        )
        self.active_calls: dict[str, TimelineEvent] = {}  # call_id -> TimelineEvent
        self.action_log: list[dict[str, Any]] = []
        self._finalized_ids: OrderedDict[str, None] = OrderedDict()  # Prevents stale draft overwriting final
        self._operator_tokens: set[str] = set()
        self._viewer_tokens: set[str] = set()
        self.dm_isol: Optional[dict[str, Any]] = None  # {"sender", "recipient", "target_lang", "auto_started_mic"}
        self._last_dm_isol: Optional[dict[str, Any]] = None
        self._dm_isol_stopped_ms: int = 0

    def issue_operator_token(self) -> str:
        tok = secrets.token_urlsafe(32)
        self._operator_tokens.add(tok)
        if len(self._operator_tokens) > 64:
            self._operator_tokens = set(list(self._operator_tokens)[-32:])
        return tok

    def is_valid_operator_token(self, token: Optional[str]) -> bool:
        return bool(token and token in self._operator_tokens)

    def issue_viewer_token(self) -> str:
        tok = secrets.token_urlsafe(24)
        self._viewer_tokens.add(tok)
        if len(self._viewer_tokens) > 256:
            self._viewer_tokens = set(list(self._viewer_tokens)[-128:])
        return tok

    def is_valid_viewer_token(self, token: Optional[str]) -> bool:
        return bool(token and token in self._viewer_tokens)

    def invalidate_viewer_tokens(self) -> None:
        self._viewer_tokens.clear()

    def sanitize_config(self, cfg: Optional[AppConfig] = None) -> dict[str, Any]:
        """Strip passwords, Room PIN, and cloud API keys before sending config to unauthenticated LAN/external viewers."""
        data = (cfg or self.cfg_mgr.config).model_dump()
        if "control" in data:
            data["control"]["operator_password"] = ""
            data["control"]["viewer_pin"] = ""
        if "ai" in data:
            data["ai"]["openai_api_key"] = ""
            data["ai"]["gemini_api_key"] = ""
            data["ai"]["deepgram_api_key"] = ""
            data["ai"]["deepl_api_key"] = ""
        return data

    def _mark_finalized(self, event_id: str) -> None:
        self._finalized_ids[event_id] = None
        if len(self._finalized_ids) > 500:
            self._finalized_ids.popitem(last=False)

    async def startup(self) -> None:
        loop = asyncio.get_running_loop()
        self.audio.attach_loop(loop)
        self.tunnel.attach_loop(loop)

        def _push_ai_progress() -> None:
            try:
                asyncio.run_coroutine_threadsafe(self.broadcast_status(), loop)
            except Exception:
                pass

        self.stt.local.set_progress_listener(_push_ai_progress)
        self.translator.local.set_progress_listener(_push_ai_progress)
        cfg = self.cfg_mgr.config
        await self.osc.start_server(cfg.control.osc_inbound_port, cfg.control.osc_inbound_enabled)
        if cfg.control.mdns_enabled:
            self.mdns.start(cfg.control.mdns_name, cfg.control.server_port)
        asyncio.create_task(self._auto_preload_cached_models())

    async def broadcast_status(self) -> None:
        await self.ws_mgr.broadcast_status(
            self.system_status(include_network_urls=True),
            self.system_status(include_network_urls=False),
        )

    async def _broadcast_status(self) -> None:
        await self.broadcast_status()

    async def _auto_preload_cached_models(self) -> None:
        """Auto-loads locally cached STT & Translator models at startup without blocking."""
        if not (sys.platform == "darwin" and platform.machine() == "arm64"):
            # On Windows/Linux, check Ollama availability quietly without forcing large model downloads
            try:
                ai = self.cfg_mgr.config.ai
                await self.translator.preload_async(ai.local_llm_model)
                await self.broadcast_status()
            except Exception as exc:
                logger.debug("Non-MLX startup probe skipped: %s", exc)
            return
        try:
            from huggingface_hub import try_to_load_from_cache

            ai = self.cfg_mgr.config.ai
            stt_cached = try_to_load_from_cache(ai.local_stt_model, "config.json")
            if isinstance(stt_cached, str):
                logger.info("Cached STT model detected (%s); warming up in background...", ai.local_stt_model)
                await self.stt.preload_async(ai.local_stt_model)
                await self.broadcast_status()
                if self.stt.local.status == "error" and "Metal" in (self.stt.local.last_error or ""):
                    return
            llm_cached = try_to_load_from_cache(ai.local_llm_model, "config.json")
            if isinstance(llm_cached, str):
                logger.info("Cached translator model detected (%s); warming up in background...", ai.local_llm_model)
                await self.translator.preload_async(ai.local_llm_model)
                await self.broadcast_status()
        except Exception as exc:
            logger.debug("Auto-preload check skipped: %s", exc)

    async def shutdown(self) -> None:
        self.simulator.stop()
        self.audio.stop_all()
        self.tunnel.stop()
        self.osc.stop_server()
        self.midi.close()
        self.mdns.stop()
        await self.stt.close()
        await self.translator.close()
        self.store.close()

    def get_channel(self, channel_id: Optional[str]) -> Optional[ChannelConfig]:
        if not channel_id:
            return None
        for ch in self.cfg_mgr.config.channels:
            if ch.id == channel_id:
                return ch
        return None

    async def handle_meters(self, payload: dict[str, Any]) -> None:
        await self.ws_mgr.broadcast({"type": "meters", "data": payload})

    async def handle_utterance(self, pkt: UtterancePacket) -> None:
        # Snapshot ISOL state BEFORE async STT (also catch utterances started during ISOL right before ISOL OFF)
        isol_snapshot = None
        if pkt.channel.id == OPERATOR_MIC_CHANNEL_ID:
            if self.dm_isol is not None:
                isol_snapshot = dict(self.dm_isol)
            elif self._last_dm_isol is not None:
                utt_dur_ms = int((pkt.pcm.size / max(1, pkt.sample_rate)) * 1000)
                utt_start_ms = pkt.timestamp_ms - utt_dur_ms
                if utt_start_ms <= self._dm_isol_stopped_ms:
                    isol_snapshot = dict(self._last_dm_isol)
        # Never run drafts for ISOL utterances (and never overwrite finalized utterances)
        if isol_snapshot is not None and not pkt.is_final:
            return
        if not pkt.is_final and pkt.utterance_id in self._finalized_ids:
            return
        cfg = self.cfg_mgr.config
        prompt = GlossaryEngine.build_stt_prompt(cfg.glossary)
        try:
            stt_res = await self.stt.transcribe(
                pcm=pkt.pcm,
                sample_rate=pkt.sample_rate,
                ai_cfg=cfg.ai,
                language=pkt.channel.source_lang,
                initial_prompt=prompt,
                is_final=pkt.is_final,
            )
        except Exception as exc:
            logger.error("STT pipeline failed: %s", exc)
            return

        if not stt_res.text:
            return
        if not pkt.is_final and pkt.utterance_id in self._finalized_ids:
            return

        # True Isolate (ISOL): route OP-MIC strictly to 1:1 DM only (zero main timeline/DB leakage)
        if isol_snapshot is not None:
            await self._emit_isolated_dm(
                raw_text=stt_res.text,
                source_lang=stt_res.detected_lang,
                isol=isol_snapshot,
            )
            return

        await self._finalize_and_emit_text(
            event_id=pkt.utterance_id,
            channel=pkt.channel,
            raw_text=stt_res.text,
            source_lang=stt_res.detected_lang,
            is_final=pkt.is_final,
            overlap=pkt.overlap_detected,
            replay_clip_id=pkt.replay_clip_id,
            engine_used=stt_res.engine + (" (fallback)" if stt_res.fallback_triggered else ""),
            latency_ms=stt_res.latency_ms,
            preset_translation=None,
        )

    async def _emit_isolated_dm(self, raw_text: str, source_lang: str, isol: dict[str, Any]) -> None:
        """Routes isolated OP-MIC speech exclusively to 1:1 DM (zero main timeline/DB leakage)."""
        cfg = self.cfg_mgr.config
        gls = GlossaryEngine.apply(raw_text, cfg.glossary)
        corrected = gls.corrected_text or raw_text
        target_lang = isol.get("target_lang") or ""
        translated = ""
        engine = "isol-mic"

        if target_lang and target_lang != source_lang:
            hint = GlossaryEngine.build_stt_prompt(cfg.glossary)
            res = await self.translator.translate_one(
                text=corrected,
                target_lang=target_lang,
                ai_cfg=cfg.ai,
                glossary_hint=hint,
                allow_lazy_local_load=(self.translator.local.status == "ready"),
            )
            if res and res.text:
                translated = res.text
                engine = f"isol-mic + {res.engine}"

        dm_payload = {
            "id": new_id("dm"),
            "timestamp_ms": int(time.time() * 1000),
            "timecode": current_timecode(),
            "sender": isol.get("sender") or _default_host_operator_name(),
            "recipient": isol.get("recipient") or "",
            "text": corrected,
            "translated": translated,
            "target_lang": target_lang,
            "engine": engine,
        }
        await self.ws_mgr.send_to_names(
            {dm_payload["sender"], dm_payload["recipient"]},
            {"type": "dm", "data": dm_payload},
        )

    async def handle_simulated_line(
        self,
        utterance_id: str,
        channel_id: str,
        source_lang: str,
        text: str,
        preset_translation: Any,
        is_final: bool,
        overlap: bool,
        replay_clip_id: Optional[str],
    ) -> None:
        ch = self.get_channel(channel_id) or (self.cfg_mgr.config.channels[0] if self.cfg_mgr.config.channels else None)
        await self._finalize_and_emit_text(
            event_id=utterance_id,
            channel=ch,
            raw_text=text,
            source_lang=source_lang,
            is_final=is_final,
            overlap=overlap,
            replay_clip_id=replay_clip_id,
            engine_used="simulator",
            latency_ms=120 if is_final else 45,
            preset_translation=preset_translation if isinstance(preset_translation, dict) else None,
        )

    async def _finalize_and_emit_text(
        self,
        event_id: str,
        channel: Optional[ChannelConfig],
        raw_text: str,
        source_lang: str,
        is_final: bool,
        overlap: bool,
        replay_clip_id: Optional[str],
        engine_used: str,
        latency_ms: int,
        preset_translation: Optional[dict[str, str]],
        sender: str = "",
    ) -> TimelineEvent:
        if not is_final and event_id in self._finalized_ids:
            return TimelineEvent(id=event_id, status="draft")

        cfg = self.cfg_mgr.config
        gls = GlossaryEngine.apply(raw_text, cfg.glossary)
        corrected = gls.corrected_text or raw_text

        translations: dict[str, str] = {}
        defer_translation = False
        if is_final:
            self._mark_finalized(event_id)
            if preset_translation:
                translations = dict(preset_translation)
            else:
                # Stage 1: Emit transcript immediately after STT; defer translation to lower priority!
                defer_translation = True

        triggered_actions: list[str] = []
        matched_keywords: list[str] = []
        highlight_color: Optional[str] = None
        emojis = list(gls.emojis)
        cue_state: Optional[str] = None

        if is_final:
            eval_res = self.cue_engine.evaluate(corrected, translations, channel, cfg)
            matched_keywords = eval_res.matched_keywords
            highlight_color = eval_res.highlight_color
            for em in eval_res.emojis:
                if em not in emojis:
                    emojis.append(em)
            cue_state = eval_res.cue_state

            # Fire OSC targets
            osc_map = {t.id: t for t in cfg.osc_targets}
            for oid in eval_res.osc_target_ids:
                target = osc_map.get(oid)
                if target and target.enabled:
                    ok, msg = self.osc.send(target)
                    triggered_actions.append(msg)
                    self._record_action("OSC", target.name, msg, ok)

            # Fire MIDI targets
            midi_map = {t.id: t for t in cfg.midi_targets}
            for mid in eval_res.midi_target_ids:
                target = midi_map.get(mid)
                if target and target.enabled:
                    ok, msg = self.midi.send(target)
                    triggered_actions.append(msg)
                    self._record_action("MIDI", target.name, msg, ok)

            # Fire CALL flash if rule requires it
            if eval_res.trigger_call:
                await self.trigger_call(
                    sender=f"AUTO: {channel.name if channel else 'Rule'}",
                    target=eval_res.call_target,
                    message=corrected,
                )

            if cue_state:
                await self.ws_mgr.broadcast({"type": "cue_update", "data": self.cue_engine.cue_status()})

        evt = TimelineEvent(
            id=event_id,
            timestamp_ms=int(time.time() * 1000),
            timecode=current_timecode(),
            type="transcript",
            channel_id=channel.id if channel else None,
            channel_name=channel.name if channel else "Unknown",
            channel_color=channel.color if channel else "#38bdf8",
            direction=channel.direction.value if channel else None,
            group_ids=list(channel.group_ids) if channel else [],
            sender=sender,
            status="final" if is_final else "draft",
            overlap_detected=overlap,
            source_lang=source_lang,
            original_text=raw_text,
            corrected_text=corrected,
            translations=translations,
            matched_keywords=matched_keywords,
            highlight_color=highlight_color,
            emojis=emojis,
            cue_state=cue_state,
            triggered_actions=triggered_actions,
            replay_clip_id=replay_clip_id,
            engine_used=engine_used,
            latency_ms=latency_ms,
        )
        if is_final:
            self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "event", "data": evt.model_dump()})

        # Stage 2: Queue lower-priority background translation after STT, then update card in-place
        if defer_translation:
            asyncio.create_task(self._translate_and_update_event(evt, channel))

        return evt

    async def _translate_and_update_event(self, evt: TimelineEvent, channel: Optional[ChannelConfig]) -> None:
        cfg = self.cfg_mgr.config
        target_langs = (
            channel.target_langs
            if channel and channel.target_langs
            else cfg.ai.default_target_langs
        )
        hint = GlossaryEngine.build_stt_prompt(cfg.glossary)
        try:
            translations, trans_engine = await self.translator.translate_multi(
                text=evt.corrected_text or evt.original_text,
                source_lang=evt.source_lang,
                target_langs=target_langs,
                ai_cfg=cfg.ai,
                glossary_hint=hint,
                allow_lazy_local_load=(self.translator.local.status == "ready"),
            )
        except Exception as exc:
            logger.warning("Background translation failed for %s: %s", evt.id, exc)
            return

        if not translations:
            return

        evt.translations = translations
        if trans_engine != "none" and trans_engine not in evt.engine_used:
            evt.engine_used = f"{evt.engine_used} + {trans_engine}"

        # Re-check translated text for localized cues (only if no cue fired on original yet)
        if not evt.cue_state:
            eval_res = self.cue_engine.evaluate(evt.corrected_text or evt.original_text, translations, channel, cfg)
            for kw in eval_res.matched_keywords:
                if kw not in evt.matched_keywords:
                    evt.matched_keywords.append(kw)
            if eval_res.highlight_color and not evt.highlight_color:
                evt.highlight_color = eval_res.highlight_color
            for em in eval_res.emojis:
                if em not in evt.emojis:
                    evt.emojis.append(em)
            if eval_res.cue_state:
                evt.cue_state = eval_res.cue_state
                await self.ws_mgr.broadcast({"type": "cue_update", "data": self.cue_engine.cue_status()})

        self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "event", "data": evt.model_dump()})

    def _record_action(self, kind: str, name: str, detail: str, ok: bool) -> None:
        entry = {
            "id": new_id("act"),
            "timecode": current_timecode(),
            "kind": kind,
            "name": name,
            "detail": detail,
            "ok": ok,
        }
        self.action_log.append(entry)
        if len(self.action_log) > 100:
            self.action_log = self.action_log[-100:]
        asyncio.create_task(self.ws_mgr.broadcast({"type": "action_log", "data": entry}))

    async def trigger_call(self, sender: str, target: str, message: str) -> TimelineEvent:
        call_id = new_id("call")
        evt = TimelineEvent(
            id=call_id,
            timestamp_ms=int(time.time() * 1000),
            timecode=current_timecode(),
            type="call",
            channel_name="CALL ALERT",
            channel_color="#ef4444",
            sender=sender or "Operator",
            original_text=message or "ATTENTION — CALL SIGNAL",
            corrected_text=message or "ATTENTION — CALL SIGNAL",
            call_id=call_id,
            call_target=target or "ALL",
            call_acks={},
        )
        self.active_calls[call_id] = evt
        self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "call", "data": evt.model_dump()})
        await self.ws_mgr.broadcast({"type": "event", "data": evt.model_dump()})
        return evt

    async def ack_call(self, call_id: str, viewer_name: str) -> Optional[TimelineEvent]:
        evt = self.active_calls.get(call_id) or self.store.get_event(call_id)
        if not evt:
            return None
        evt.call_acks[viewer_name or "Crew"] = int(time.time() * 1000)
        self.active_calls[call_id] = evt
        self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "call_ack", "data": evt.model_dump()})
        return evt

    async def send_chat(self, sender: str, text: str, channel_id: Optional[str] = None) -> TimelineEvent:
        ch = self.get_channel(channel_id)
        if ch is not None:
            # ProdCom-style hybrid text directly injected into an audio channel (with translation & cues!)
            return await self._finalize_and_emit_text(
                event_id=new_id("txt"),
                channel=ch,
                raw_text=text,
                source_lang=ch.source_lang if ch.source_lang != "auto" else "ko",
                is_final=True,
                overlap=False,
                replay_clip_id=None,
                engine_used="manual-text",
                latency_ms=0,
                preset_translation=None,
                sender=sender or "Operator",
            )
        # SHOWCOMM-style global Crew Chat
        evt = TimelineEvent(
            id=new_id("chat"),
            timestamp_ms=int(time.time() * 1000),
            timecode=current_timecode(),
            type="chat",
            channel_name="CREW CHAT",
            channel_color="#6366f1",
            sender=sender or "Operator",
            original_text=text,
            corrected_text=text,
        )
        self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "event", "data": evt.model_dump()})
        return evt

    async def add_marker(self, label: str, sender: str = "Operator") -> TimelineEvent:
        evt = TimelineEvent(
            id=new_id("mrk"),
            timestamp_ms=int(time.time() * 1000),
            timecode=current_timecode(),
            type="marker",
            channel_name="CUE MARKER",
            channel_color="#f59e0b",
            sender=sender,
            original_text=label,
            corrected_text=label,
        )
        self.store.upsert_event(evt)
        await self.ws_mgr.broadcast({"type": "event", "data": evt.model_dump()})
        return evt

    async def handle_inbound_osc(self, address: str, args: list[Any]) -> None:
        self._record_action("OSC-IN", address, f"{address} {args}", True)
        if address == "/hub/call":
            msg = str(args[0]) if args else "OSC CALL SIGNAL"
            await self.trigger_call(sender="OSC Remote", target="ALL", message=msg)
        elif address == "/hub/marker":
            label = str(args[0]) if args else "OSC Marker"
            await self.add_marker(label, sender="OSC Remote")
        elif address == "/hub/clear_cue":
            self.cue_engine.clear_cue()
            await self.ws_mgr.broadcast({"type": "cue_update", "data": self.cue_engine.cue_status()})
        elif address.startswith("/hub/mute/"):
            ch_id = address.split("/hub/mute/", 1)[1]
            ch = self.get_channel(ch_id)
            if ch:
                ch.muted = bool(args[0]) if args else (not ch.muted)
                self.cfg_mgr.save()
                await self.ws_mgr.broadcast_config(self.cfg_mgr.config.model_dump(), self.sanitize_config())

    def system_status(self, include_network_urls: bool = True) -> dict[str, Any]:
        cfg = self.cfg_mgr.config
        ip = get_lan_ip()
        tunnel_st = self.tunnel.status()
        if not include_network_urls:
            tunnel_st = {**tunnel_st, "public_url": None}
        host_info = _host_os_info()
        return {
            "host_os": host_info["host_os"],
            "host_label": host_info["host_label"],
            "local_ai_engine": host_info["local_ai_engine"],
            "lan_ip": ip if include_network_urls else "",
            "lan_url": f"http://{ip}:{cfg.control.server_port}" if include_network_urls else "",
            "mdns_url": (f"http://{self.mdns.hostname}:{cfg.control.server_port}" if self.mdns.active else None) if include_network_urls else None,
            "audio": self.audio.status(),
            "simulator_running": self.simulator.running,
            "ring_buffer": self.ring_buffer.stats(),
            "ai": {
                "routing_mode": cfg.ai.routing_mode.value,
                "local_stt": self.stt.local.info(),
                "local_translator": self.translator.local.info(),
                "mlx_queue": mlx_gpu_queue.stats(),
                "cloud_stt_provider": cfg.ai.cloud_stt_provider,
                "cloud_translator_provider": cfg.ai.cloud_translator_provider,
                "online_stt_healthy": self.stt.online_healthy,
                "online_translator_healthy": self.translator.online_healthy,
                "last_cloud_error": self.stt.last_cloud_error or self.translator.last_cloud_error,
            },
            "osc": self.osc.status(),
            "midi_ports": self.midi.list_ports(),
            "cue": self.cue_engine.cue_status(),
            "dm_isol": self.dm_isol,
            "tunnel": tunnel_st,
            "viewers": self.ws_mgr.list_viewers(),
        }


runtime = IntercomHubRuntime()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await runtime.startup()
    yield
    await runtime.shutdown()


app = FastAPI(title="CommsHub — Live Intercom AI Hub", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Request Schemas ---
class ChatRequest(BaseModel):
    sender: str = "Operator"
    text: str
    channel_id: Optional[str] = None


class CallRequest(BaseModel):
    sender: str = "Operator"
    target: str = "ALL"
    message: str = "ATTENTION — PLEASE CHECK INTERCOM"


class CallAckRequest(BaseModel):
    viewer_name: str = "Crew"


class MarkerRequest(BaseModel):
    label: str
    sender: str = "Operator"


class PreloadRequest(BaseModel):
    load_stt: bool = True
    load_translator: bool = True


class ConversationRequest(BaseModel):
    text: str
    source_lang: str = "ko"
    target_lang: str = "en"
    speaker: str = "Local"


class DirectMessageRequest(BaseModel):
    sender: str
    recipient: str
    text: str
    target_lang: str = ""  # Optional auto-translation language ("ko", "en", "ja", "zh", or "" for none)


class DMIsolRequest(BaseModel):
    sender: str = ""
    recipient: str
    target_lang: str = ""


class OperatorAuthRequest(BaseModel):
    password: str = ""


class ViewerPinRequest(BaseModel):
    pin: str = ""


def _is_proxied_request(request: Request) -> bool:
    return bool(
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for")
        or request.headers.get("cf-ray")
    )


def _is_localhost(request: Request) -> bool:
    if _is_proxied_request(request) or request.headers.get("x-simulate-remote"):
        return False
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _is_operator_request(request: Request) -> bool:
    if _is_localhost(request):
        return True
    token = request.headers.get("x-operator-token")
    return runtime.is_valid_operator_token(token)


def _is_viewer_authorized(request: Request) -> bool:
    if _is_operator_request(request):
        return True
    required_pin = (runtime.cfg_mgr.config.control.viewer_pin or "").strip()
    if not required_pin:
        return True
    v_tok = request.headers.get("x-viewer-token") or request.query_params.get("pin_token")
    if runtime.is_valid_viewer_token(v_tok):
        return True
    # Allow direct query ?pin=... for OBS/Multiviewer overlay URLs
    q_pin = request.query_params.get("pin")
    if q_pin and q_pin == required_pin:
        return True
    return False


async def require_operator(request: Request) -> None:
    if not _is_operator_request(request):
        raise HTTPException(status_code=403, detail="오퍼레이터 권한이 필요합니다. 잠금을 먼저 해제하세요.")


async def require_viewer(request: Request) -> None:
    if not _is_viewer_authorized(request):
        raise HTTPException(status_code=401, detail="입장 PIN 인증이 필요합니다.")


# --- REST API Endpoints ---
@app.get("/api/health")
async def api_health():
    return {"ok": True, "app": "CommsHub"}


@app.get("/api/auth/pin-required")
async def api_pin_required(request: Request):
    required_pin = (runtime.cfg_mgr.config.control.viewer_pin or "").strip()
    is_local = _is_localhost(request)
    authorized = _is_viewer_authorized(request)
    return {
        "is_local_host": is_local,
        "pin_required": bool(required_pin) and not is_local,
        "authorized": authorized,
    }


@app.post("/api/auth/verify-pin")
async def api_verify_pin(req: ViewerPinRequest):
    expected = (runtime.cfg_mgr.config.control.viewer_pin or "").strip()
    if not expected or req.pin.strip() == expected:
        token = runtime.issue_viewer_token()
        return {"ok": True, "viewer_token": token}
    raise HTTPException(status_code=403, detail="입장 PIN이 일치하지 않습니다.")


@app.post("/api/auth/verify-operator")
async def api_verify_operator(req: OperatorAuthRequest):
    expected = runtime.cfg_mgr.config.control.operator_password or ""
    if not expected or req.password == expected:
        token = runtime.issue_operator_token()
        return {"ok": True, "token": token, "config": runtime.cfg_mgr.config.model_dump()}
    raise HTTPException(status_code=403, detail="비밀번호가 일치하지 않습니다.")


@app.get("/api/auth/check-operator")
async def api_check_operator(request: Request):
    return {"ok": _is_operator_request(request)}


@app.get("/api/status", dependencies=[Depends(require_viewer)])
async def api_status(request: Request):
    return runtime.system_status(include_network_urls=_is_operator_request(request))


@app.get("/api/config", dependencies=[Depends(require_viewer)])
async def api_get_config(request: Request):
    if _is_operator_request(request):
        return runtime.cfg_mgr.config.model_dump()
    return runtime.sanitize_config()


@app.put("/api/config", dependencies=[Depends(require_operator)])
async def api_save_config(new_cfg: AppConfig):
    old_port = runtime.cfg_mgr.config.control.osc_inbound_port
    old_enabled = runtime.cfg_mgr.config.control.osc_inbound_enabled
    old_pin = runtime.cfg_mgr.config.control.viewer_pin
    runtime.cfg_mgr.save(new_cfg)
    if new_cfg.control.viewer_pin != old_pin:
        runtime.invalidate_viewer_tokens()
    runtime.ring_buffer.set_enabled(new_cfg.audio.ram_replay_enabled)
    if new_cfg.control.osc_inbound_port != old_port or new_cfg.control.osc_inbound_enabled != old_enabled:
        await runtime.osc.start_server(new_cfg.control.osc_inbound_port, new_cfg.control.osc_inbound_enabled)
    await runtime.ws_mgr.broadcast_config(new_cfg.model_dump(), runtime.sanitize_config(new_cfg))
    await runtime.broadcast_status()
    return new_cfg.model_dump()


@app.post("/api/channels/expand/{count}", dependencies=[Depends(require_operator)])
async def api_expand_channels(count: int):
    """Resize intercom channels bidirectionally between 8x8 (16ch) and 32x32 (64ch), preserving OP-MIC."""
    target = max(16, min(64, count))
    cfg = runtime.cfg_mgr.config
    op_chs = [c for c in cfg.channels if c.id == OPERATOR_MIC_CHANNEL_ID]
    intercom_chs = [c for c in cfg.channels if c.id != OPERATOR_MIC_CHANNEL_ID]
    existing = len(intercom_chs)

    if target < existing:
        intercom_chs = intercom_chs[:target]
    elif target > existing:
        for idx in range(existing + 1, target + 1):
            is_rx = idx % 2 == 1
            intercom_chs.append(
                ChannelConfig(
                    id=f"ch_ext_{idx}",
                    index=idx,
                    name=f"Ext {'Remote RX' if is_rx else 'House TX'} {idx}",
                    short_label=f"{'RX' if is_rx else 'TX'}-{idx}",
                    color="#38bdf8" if is_rx else "#10b981",
                    direction=Direction.RX_OVERSEAS if is_rx else Direction.TX_LOCAL,
                    physical_input=idx,
                    enabled=False,
                    source_lang="en" if is_rx else "ko",
                    target_langs=["ko"] if is_rx else ["en"],
                    group_ids=["grp_overseas" if is_rx else "grp_local"],
                )
            )

    cfg.channels = op_chs + intercom_chs
    cfg.audio.max_channels = target
    runtime.cfg_mgr.save(cfg)
    if runtime.audio.status().get("running"):
        runtime.audio.start()
        await runtime.broadcast_status()
    await runtime.ws_mgr.broadcast_config(cfg.model_dump(), runtime.sanitize_config(cfg))
    return {"channels": len(cfg.channels), "intercom_channels": len(intercom_chs)}


@app.post("/api/channels/{channel_id}/toggle-mute", dependencies=[Depends(require_operator)])
async def api_toggle_mute(channel_id: str):
    ch = runtime.get_channel(channel_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Channel not found")
    ch.muted = not ch.muted
    runtime.cfg_mgr.save()
    await runtime.ws_mgr.broadcast_config(runtime.cfg_mgr.config.model_dump(), runtime.sanitize_config())
    return {"channel_id": channel_id, "muted": ch.muted}


@app.get("/api/audio/devices", dependencies=[Depends(require_operator)])
async def api_audio_devices():
    return {"devices": list_audio_devices()}


@app.post("/api/audio/start", dependencies=[Depends(require_operator)])
async def api_audio_start():
    runtime.simulator.stop()
    st = runtime.audio.start()
    await runtime.broadcast_status()
    return st


@app.post("/api/audio/stop", dependencies=[Depends(require_operator)])
async def api_audio_stop():
    runtime.audio.stop()
    await runtime.broadcast_status()
    return runtime.audio.status()


@app.post("/api/audio/operator-mic/start", dependencies=[Depends(require_operator)])
async def api_op_mic_start():
    st = runtime.audio.start_operator_mic()
    await runtime.broadcast_status()
    return st


@app.post("/api/audio/operator-mic/stop", dependencies=[Depends(require_operator)])
async def api_op_mic_stop():
    if runtime.dm_isol is not None:
        runtime._last_dm_isol = dict(runtime.dm_isol)
        runtime._dm_isol_stopped_ms = int(time.time() * 1000)
        runtime.dm_isol = None
    runtime.audio.stop_operator_mic()
    await runtime.broadcast_status()
    return runtime.audio.status()


@app.post("/api/simulator/start", dependencies=[Depends(require_operator)])
async def api_sim_start():
    if runtime.dm_isol is not None:
        runtime._last_dm_isol = dict(runtime.dm_isol)
        runtime._dm_isol_stopped_ms = int(time.time() * 1000)
        runtime.dm_isol = None
    runtime.audio.stop_all()
    runtime.simulator.start()
    await runtime.broadcast_status()
    return {"simulator_running": True}


@app.post("/api/simulator/stop", dependencies=[Depends(require_operator)])
async def api_sim_stop():
    runtime.simulator.stop()
    await runtime.broadcast_status()
    return {"simulator_running": False}


@app.post("/api/tunnel/start", dependencies=[Depends(require_operator)])
async def api_tunnel_start():
    st = runtime.tunnel.start(runtime.cfg_mgr.config.control.server_port)
    await runtime.broadcast_status()
    return st


@app.post("/api/tunnel/stop", dependencies=[Depends(require_operator)])
async def api_tunnel_stop():
    st = runtime.tunnel.stop()
    await runtime.broadcast_status()
    return st


@app.post("/api/ai/preload", dependencies=[Depends(require_operator)])
async def api_ai_preload(req: PreloadRequest):
    """Downloads (once) and loads Built-in M4 MLX STT & Translator models in the background."""
    cfg = runtime.cfg_mgr.config.ai

    async def _worker():
        if req.load_stt:
            await runtime.stt.preload_async(cfg.local_stt_model)
            await runtime.broadcast_status()
        if req.load_translator:
            await runtime.translator.preload_async(cfg.local_llm_model)
            await runtime.broadcast_status()

    asyncio.create_task(_worker())
    return {"started": True, "stt_model": cfg.local_stt_model, "llm_model": cfg.local_llm_model}


@app.post("/api/conversation/translate", dependencies=[Depends(require_viewer)])
async def api_conversation_translate(req: ConversationRequest):
    cfg = runtime.cfg_mgr.config
    hint = GlossaryEngine.build_stt_prompt(cfg.glossary)
    res = await runtime.translator.translate_one(
        text=req.text,
        target_lang=req.target_lang,
        ai_cfg=cfg.ai,
        glossary_hint=hint,
        allow_lazy_local_load=True,
    )
    return {
        "original": req.text,
        "translated": res.text if res else f"[번역 모델 준비 필요] {req.text}",
        "engine": res.engine if res else "not_loaded",
        "latency_ms": res.latency_ms if res else 0,
    }


@app.get("/api/events", dependencies=[Depends(require_viewer)])
async def api_list_events(limit: int = Query(default=300, le=2000)):
    return {
        "events": [e.model_dump() for e in runtime.store.list_events(limit=limit)],
        "action_log": runtime.action_log,
        "cue": runtime.cue_engine.cue_status(),
    }


@app.delete("/api/events", dependencies=[Depends(require_operator)])
async def api_clear_events():
    runtime.store.clear_session()
    runtime.ring_buffer.clear()
    runtime.cue_engine.clear_cue()
    runtime.active_calls.clear()
    runtime.action_log.clear()
    await runtime.ws_mgr.broadcast({"type": "session_cleared", "data": {}})
    await runtime.ws_mgr.broadcast({"type": "cue_update", "data": runtime.cue_engine.cue_status()})
    return {"cleared": True}


@app.get("/api/export/{fmt}", dependencies=[Depends(require_viewer)])
async def api_export(fmt: str):
    if fmt not in ("txt", "srt", "csv", "json"):
        raise HTTPException(status_code=400, detail="Unsupported format")
    body, mime = runtime.store.export_text(fmt)
    return Response(
        content=body.encode("utf-8"),
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="commshub-session.{fmt}"'},
    )


@app.get("/api/replay/{clip_id}", dependencies=[Depends(require_viewer)])
async def api_replay_clip(clip_id: str):
    wav = runtime.ring_buffer.get_clip_wav(clip_id)
    if wav is None:
        raise HTTPException(status_code=404, detail="Audio clip expired or privacy mode enabled")
    return Response(content=wav, media_type="audio/wav")


@app.post("/api/chat", dependencies=[Depends(require_viewer)])
async def api_send_chat(req: ChatRequest):
    evt = await runtime.send_chat(req.sender, req.text, req.channel_id)
    return evt.model_dump()


@app.post("/api/dm", dependencies=[Depends(require_viewer)])
async def api_send_dm(req: DirectMessageRequest):
    """Send a private 1:1 crew message (separate from main show timeline) with optional translation."""
    text = req.text.strip()
    if not text or not req.recipient.strip():
        raise HTTPException(status_code=400, detail="수신자와 메시지를 입력해 주세요.")

    translated = ""
    engine = "direct"
    if req.target_lang:
        cfg = runtime.cfg_mgr.config
        hint = GlossaryEngine.build_stt_prompt(cfg.glossary)
        res = await runtime.translator.translate_one(
            text=text,
            target_lang=req.target_lang,
            ai_cfg=cfg.ai,
            glossary_hint=hint,
            allow_lazy_local_load=(runtime.translator.local.status == "ready"),
        )
        if res and res.text:
            translated = res.text
            engine = res.engine

    dm_payload = {
        "id": new_id("dm"),
        "timestamp_ms": int(time.time() * 1000),
        "timecode": current_timecode(),
        "sender": req.sender.strip() or "Crew",
        "recipient": req.recipient.strip(),
        "text": text,
        "translated": translated,
        "target_lang": req.target_lang,
        "engine": engine,
    }
    await runtime.ws_mgr.send_to_names({dm_payload["sender"], dm_payload["recipient"]}, {"type": "dm", "data": dm_payload})
    return dm_payload


@app.post("/api/dm/isol/start", dependencies=[Depends(require_operator)])
async def api_dm_isol_start(req: DMIsolRequest):
    if not req.recipient.strip():
        raise HTTPException(status_code=400, detail="1:1 ISOL 대상 크루를 먼저 선택해 주세요.")
    was_running = runtime.audio.status().get("operator_mic_running", False)
    auto_started = False
    if not was_running:
        st = runtime.audio.start_operator_mic()
        if not st.get("operator_mic_running"):
            raise HTTPException(status_code=500, detail=st.get("operator_mic_error") or "OP 마이크 시작 실패")
        auto_started = True
    runtime.dm_isol = {
        "sender": req.sender.strip() or _default_host_operator_name(),
        "recipient": req.recipient.strip(),
        "target_lang": req.target_lang,
        "auto_started_mic": auto_started,
    }
    await runtime.broadcast_status()
    return {"ok": True, "dm_isol": runtime.dm_isol}


@app.post("/api/dm/isol/stop", dependencies=[Depends(require_operator)])
async def api_dm_isol_stop():
    prev = runtime.dm_isol
    if prev is not None:
        runtime._last_dm_isol = dict(prev)
        runtime._dm_isol_stopped_ms = int(time.time() * 1000)
    runtime.dm_isol = None
    if prev and prev.get("auto_started_mic"):
        runtime.audio.stop_operator_mic()
    await runtime.broadcast_status()
    return {"ok": True, "dm_isol": None}


@app.post("/api/call", dependencies=[Depends(require_viewer)])
async def api_send_call(req: CallRequest):
    evt = await runtime.trigger_call(req.sender, req.target, req.message)
    return evt.model_dump()


@app.post("/api/call/{call_id}/ack", dependencies=[Depends(require_viewer)])
async def api_ack_call(call_id: str, req: CallAckRequest):
    evt = await runtime.ack_call(call_id, req.viewer_name)
    if not evt:
        raise HTTPException(status_code=404, detail="Call not found")
    return evt.model_dump()


@app.post("/api/marker", dependencies=[Depends(require_viewer)])
async def api_marker(req: MarkerRequest):
    evt = await runtime.add_marker(req.label, req.sender)
    return evt.model_dump()


@app.post("/api/cue/clear", dependencies=[Depends(require_operator)])
async def api_clear_cue():
    runtime.cue_engine.clear_cue()
    await runtime.ws_mgr.broadcast({"type": "cue_update", "data": runtime.cue_engine.cue_status()})
    return runtime.cue_engine.cue_status()


@app.post("/api/osc/test-direct", dependencies=[Depends(require_operator)])
async def api_test_osc_direct(target: OSCTarget):
    ok, msg = runtime.osc.send(target)
    runtime._record_action("OSC-TEST", target.name, msg, ok)
    return {"ok": ok, "detail": msg}


@app.post("/api/osc/test/{target_id}", dependencies=[Depends(require_operator)])
async def api_test_osc(target_id: str):
    for t in runtime.cfg_mgr.config.osc_targets:
        if t.id == target_id:
            ok, msg = runtime.osc.send(t)
            runtime._record_action("OSC-TEST", t.name, msg, ok)
            return {"ok": ok, "detail": msg}
    raise HTTPException(status_code=404, detail="OSC target not found")


@app.post("/api/midi/test-direct", dependencies=[Depends(require_operator)])
async def api_test_midi_direct(target: MIDITarget):
    ok, msg = runtime.midi.send(target)
    runtime._record_action("MIDI-TEST", target.name, msg, ok)
    return {"ok": ok, "detail": msg}


@app.post("/api/midi/test/{target_id}", dependencies=[Depends(require_operator)])
async def api_test_midi(target_id: str):
    for t in runtime.cfg_mgr.config.midi_targets:
        if t.id == target_id:
            ok, msg = runtime.midi.send(t)
            runtime._record_action("MIDI-TEST", t.name, msg, ok)
            return {"ok": ok, "detail": msg}
    raise HTTPException(status_code=404, detail="MIDI target not found")


# --- Bitfocus Companion Convenience Endpoints ---
@app.post("/api/companion/call")
async def api_companion_call(message: str = "COMPANION CALL", target: str = "ALL"):
    evt = await runtime.trigger_call("Stream Deck / Companion", target, message)
    return {"ok": True, "call_id": evt.call_id}


@app.post("/api/companion/marker")
async def api_companion_marker(label: str = "CUE MARKER"):
    evt = await runtime.add_marker(label, sender="Stream Deck / Companion")
    return {"ok": True, "event_id": evt.id}


@app.post("/api/companion/cue/clear")
async def api_companion_cue_clear():
    runtime.cue_engine.clear_cue()
    await runtime.ws_mgr.broadcast({"type": "cue_update", "data": runtime.cue_engine.cue_status()})
    return {"ok": True}


# --- WebSocket Realtime Stream ---
@app.websocket("/ws")
async def ws_endpoint(
    ws: WebSocket,
    name: str = Query(default=""),
    role: str = Query(default=""),
    mode: str = Query(default="dashboard"),
    token: str = Query(default=""),
    pin_token: str = Query(default=""),
    pin: str = Query(default=""),
):
    raw_host = ws.client.host if ws.client else "unknown"
    proxied = bool(ws.headers.get("cf-connecting-ip") or ws.headers.get("x-forwarded-for") or ws.headers.get("cf-ray"))
    is_local_pre = (not proxied) and raw_host in ("127.0.0.1", "::1", "localhost")
    is_op_pre = is_local_pre or runtime.is_valid_operator_token(token)
    required_pin = (runtime.cfg_mgr.config.control.viewer_pin or "").strip()

    if required_pin and not is_op_pre:
        pin_ok = runtime.is_valid_viewer_token(pin_token) or (bool(pin) and pin == required_pin)
        if not pin_ok:
            await ws.accept()
            await ws.send_json({"type": "auth_required", "data": {"pin_required": True}})
            await ws.close(code=4401)
            return

    cid, is_local, client_ip = await runtime.ws_mgr.connect(ws, name=name, role=role, mode=mode)
    is_op = is_local or runtime.is_valid_operator_token(token)
    runtime.ws_mgr.mark_operator(cid, is_op)
    cfg_payload = runtime.cfg_mgr.config.model_dump() if is_op else runtime.sanitize_config()
    await ws.send_json(
        {
            "type": "init",
            "data": {
                "client_id": cid,
                "is_local_host": is_local,
                "is_operator_verified": is_op,
                "client_ip": client_ip,
                "config": cfg_payload,
                "status": runtime.system_status(include_network_urls=is_op),
                "events": [e.model_dump() for e in runtime.store.list_events(limit=300)],
                "action_log": runtime.action_log,
            },
        }
    )
    await runtime.ws_mgr.broadcast({"type": "viewers", "data": runtime.ws_mgr.list_viewers()})
    try:
        while True:
            msg = await ws.receive_json()
            mtype = msg.get("type")
            if mtype == "profile":
                runtime.ws_mgr.update_profile(cid, name=msg.get("name"), role=msg.get("role"))
                if msg.get("token") is not None:
                    runtime.ws_mgr.mark_operator(cid, is_local or runtime.is_valid_operator_token(msg.get("token")))
                await runtime.ws_mgr.broadcast({"type": "viewers", "data": runtime.ws_mgr.list_viewers()})
            elif mtype == "ack_call" and msg.get("call_id"):
                await runtime.ack_call(msg["call_id"], msg.get("viewer_name") or name)
            elif mtype == "ping":
                await ws.send_json({"type": "pong", "ts": int(time.time() * 1000)})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        runtime.ws_mgr.disconnect(cid)
        await runtime.ws_mgr.broadcast({"type": "viewers", "data": runtime.ws_mgr.list_viewers()})


# --- Static Frontend Hosting (Mac + Windows Browser Clients) ---
if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    if full_path.startswith("api/") or full_path == "ws":
        raise HTTPException(status_code=404, detail="Not found")
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(
            str(index_file),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
        )
    return Response(
        content="<h1>Intercom AI Hub Backend Running</h1><p>Build frontend in frontend/ to serve UI.</p>",
        media_type="text/html",
    )


if __name__ == "__main__":
    import uvicorn

    port = runtime.cfg_mgr.config.control.server_port
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
