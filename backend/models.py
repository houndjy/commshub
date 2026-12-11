from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


def new_id(prefix: str = "evt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Direction(str, Enum):
    RX_OVERSEAS = "rx_clearcom"
    TX_LOCAL = "tx_laon"
    INTERNAL = "internal"


class InputPreset(str, Enum):
    INTERCOM = "intercom"              # 300Hz - 3.8kHz narrowband intercom bandpass
    SPEECH_OVER_MUSIC = "speech_music" # Strong vocal presence emphasis for noisy FOH/PA
    CLEAN = "clean"                    # Full-band studio/mic


class RoutingMode(str, Enum):
    LOCAL_ONLY = "local_only"          # Built-in M4 MLX only (100% offline)
    ONLINE_FIRST = "online_first"      # Cloud first -> automatic local M4 fallback
    LOCAL_FIRST = "local_first"        # Built-in M4 first -> optional cloud fallback


class ChannelConfig(BaseModel):
    id: str
    index: int                         # 1-based logical slot (1..32)
    name: str
    short_label: str                   # e.g. "CC-1", "LN-1"
    color: str = "#38bdf8"
    direction: Direction = Direction.RX_OVERSEAS
    physical_input: Optional[int] = None  # 1-based hardware audio channel (None = unassigned)
    enabled: bool = True
    muted: bool = False
    preset: InputPreset = InputPreset.INTERCOM
    source_lang: str = "auto"          # "auto", "en", "ko", "ja", "zh", "es", "pt"
    target_langs: list[str] = Field(default_factory=lambda: ["ko", "en"])
    gain_db: float = 0.0
    vad_threshold: float = 0.018
    group_ids: list[str] = Field(default_factory=list)


class GroupConfig(BaseModel):
    id: str
    name: str
    color: str = "#6366f1"
    description: str = ""


class GlossaryEntry(BaseModel):
    id: str = Field(default_factory=lambda: new_id("gls"))
    wrong: str                         # Misrecognized word or regex pattern
    correct: str                       # Canonical broadcast term or replacement
    is_regex: bool = False
    emoji: str = ""                    # Optional ProdCom-style emoji replacement/tag
    boost_stt: bool = True             # Include in STT prompt/vocabulary boosting
    note: str = ""


class OSCTarget(BaseModel):
    id: str = Field(default_factory=lambda: new_id("osc"))
    name: str
    host: str = "127.0.0.1"
    port: int = 8000
    address: str = "/companion/press/1/1"
    args: list[Any] = Field(default_factory=list)
    enabled: bool = True


class MIDITarget(BaseModel):
    id: str = Field(default_factory=lambda: new_id("midi"))
    name: str
    port_name: str = ""
    msg_type: Literal["note_on", "control_change", "program_change"] = "note_on"
    channel: int = 0                   # 0..15
    note_or_cc: int = 60
    value: int = 127
    enabled: bool = True


class AutomationRule(BaseModel):
    id: str = Field(default_factory=lambda: new_id("rule"))
    name: str
    pattern: str                       # Comma-separated keywords or regex
    is_regex: bool = False
    enabled: bool = True
    channel_ids: list[str] = Field(default_factory=list)  # Empty = all channels
    group_ids: list[str] = Field(default_factory=list)
    cooldown_sec: float = 2.0
    highlight_color: str = "#f59e0b"
    emoji: str = ""
    cue_state: Optional[Literal["STANDBY", "READY", "GO", "HOLD", "CLEAR"]] = None
    trigger_call: bool = False
    call_target: str = "ALL"
    osc_target_ids: list[str] = Field(default_factory=list)
    midi_target_ids: list[str] = Field(default_factory=list)


class AIConfig(BaseModel):
    routing_mode: RoutingMode = RoutingMode.LOCAL_ONLY
    local_stt_model: str = "mlx-community/whisper-large-v3-turbo"
    local_llm_model: str = "mlx-community/Qwen2.5-3B-Instruct-4bit"
    cloud_stt_provider: Literal["none", "openai", "deepgram", "gemini"] = "none"
    cloud_translator_provider: Literal["none", "openai", "gemini", "deepl"] = "none"
    openai_api_key: str = ""
    gemini_api_key: str = ""
    deepgram_api_key: str = ""
    deepl_api_key: str = ""
    fallback_timeout_sec: float = 4.0
    enable_draft_streaming: bool = True
    default_target_langs: list[str] = Field(default_factory=lambda: ["ko", "en"])


class AudioEngineConfig(BaseModel):
    input_device_index: Optional[int] = None
    input_device_name: str = "Default System Input"
    operator_mic_device_index: Optional[int] = None
    operator_mic_device_name: str = "Default System Mic"
    operator_mic_input_channel: int = 1
    sample_rate: int = 16000
    max_channels: int = 16             # Default 8/8, scalable to 32
    echo_suppression_enabled: bool = True
    echo_window_ms: int = 90
    echo_ratio_threshold: float = 0.55
    overlap_detection_enabled: bool = True
    ram_replay_enabled: bool = True    # Privacy toggle: disable to wipe RAM buffers
    ram_replay_seconds: int = 60
    silence_finalize_ms: int = 550
    max_utterance_sec: float = 12.0


class ControlIOConfig(BaseModel):
    osc_inbound_enabled: bool = True
    osc_inbound_port: int = 9000
    midi_inbound_enabled: bool = False
    midi_inbound_port: str = ""
    mdns_enabled: bool = True
    mdns_name: str = "intercom-hub"
    server_port: int = 8765
    operator_password: str = "1234"
    viewer_pin: str = "0000"


class AppConfig(BaseModel):
    session_name: str = "Live Show — Clear-Com ↔ LAON"
    channels: list[ChannelConfig] = Field(default_factory=list)
    groups: list[GroupConfig] = Field(default_factory=list)
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    osc_targets: list[OSCTarget] = Field(default_factory=list)
    midi_targets: list[MIDITarget] = Field(default_factory=list)
    rules: list[AutomationRule] = Field(default_factory=list)
    ai: AIConfig = Field(default_factory=AIConfig)
    audio: AudioEngineConfig = Field(default_factory=AudioEngineConfig)
    control: ControlIOConfig = Field(default_factory=ControlIOConfig)


class TimelineEvent(BaseModel):
    id: str = Field(default_factory=lambda: new_id("evt"))
    timestamp_ms: int = Field(default_factory=lambda: int(time.time() * 1000))
    timecode: str = ""
    type: Literal["transcript", "chat", "call", "system_trigger", "marker"] = "transcript"
    channel_id: Optional[str] = None
    channel_name: str = ""
    channel_color: str = "#38bdf8"
    direction: Optional[str] = None
    group_ids: list[str] = Field(default_factory=list)
    sender: str = ""
    status: Literal["draft", "final"] = "final"
    overlap_detected: bool = False
    source_lang: str = "auto"
    original_text: str = ""
    corrected_text: str = ""
    translations: dict[str, str] = Field(default_factory=dict)
    matched_keywords: list[str] = Field(default_factory=list)
    highlight_color: Optional[str] = None
    emojis: list[str] = Field(default_factory=list)
    cue_state: Optional[str] = None
    triggered_actions: list[str] = Field(default_factory=list)
    replay_clip_id: Optional[str] = None
    engine_used: str = ""
    latency_ms: int = 0
    call_id: Optional[str] = None
    call_target: Optional[str] = None
    call_acks: dict[str, int] = Field(default_factory=dict)  # viewer_name -> ack_timestamp_ms
