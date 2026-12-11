from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from models import (
    AIConfig,
    AppConfig,
    AudioEngineConfig,
    AutomationRule,
    ChannelConfig,
    ControlIOConfig,
    Direction,
    GlossaryEntry,
    GroupConfig,
    InputPreset,
    MIDITarget,
    OSCTarget,
)

if getattr(sys, "frozen", False):
    DATA_DIR = Path(sys.executable).resolve().parent / "data"
else:
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "config.json"


OPERATOR_MIC_CHANNEL_ID = "ch_op_mic"


def build_operator_mic_channel() -> ChannelConfig:
    return ChannelConfig(
        id=OPERATOR_MIC_CHANNEL_ID,
        index=0,
        name="Operator Mic (OP)",
        short_label="OP-MIC",
        color="#f59e0b",
        direction=Direction.INTERNAL,
        physical_input=None,  # Dedicated operator mic stream, separate from intercom matrix channels
        enabled=True,
        muted=False,
        preset=InputPreset.CLEAN,
        source_lang="auto",
        target_langs=["ko", "en"],
        gain_db=0.0,
        vad_threshold=0.020,
        group_ids=["grp_showcall"],
    )


def build_default_config() -> AppConfig:
    """Universal default 8x8 (16-channel) Live Intercom + dedicated Operator Mic configuration."""
    groups = [
        GroupConfig(id="grp_overseas", name="Remote / External (RX)", color="#0ea5e9", description="External or remote intercom receive lines (RX 1~8)"),
        GroupConfig(id="grp_local", name="House / Local (TX)", color="#10b981", description="Local house intercom transmit lines (TX 1~8)"),
        GroupConfig(id="grp_showcall", name="Show Call / PD", color="#f59e0b", description="Director & Technical Director cue lines"),
        GroupConfig(id="grp_audio", name="Audio / FOH", color="#a855f7", description="FOH, Monitor & Broadcast Audio engineers"),
        GroupConfig(id="grp_video", name="Camera / Video", color="#ec4899", description="Camera operators, Switcher & Video engineers"),
    ]

    rx_specs = [
        ("Show Call (RX-1)", "RX-1", "#38bdf8", ["grp_overseas", "grp_showcall"], InputPreset.INTERCOM),
        ("Tech Director (RX-2)", "RX-2", "#0ea5e9", ["grp_overseas", "grp_showcall"], InputPreset.INTERCOM),
        ("Audio / FOH (RX-3)", "RX-3", "#a855f7", ["grp_overseas", "grp_audio"], InputPreset.SPEECH_OVER_MUSIC),
        ("Video / Cam (RX-4)", "RX-4", "#ec4899", ["grp_overseas", "grp_video"], InputPreset.INTERCOM),
        ("Lighting / GFX (RX-5)", "RX-5", "#f97316", ["grp_overseas"], InputPreset.INTERCOM),
        ("Stage / Floor (RX-6)", "RX-6", "#eab308", ["grp_overseas"], InputPreset.SPEECH_OVER_MUSIC),
        ("Aux / Spare 1 (RX-7)", "RX-7", "#64748b", ["grp_overseas"], InputPreset.INTERCOM),
        ("Aux / Spare 2 (RX-8)", "RX-8", "#64748b", ["grp_overseas"], InputPreset.INTERCOM),
    ]

    tx_specs = [
        ("House PD / Director (TX-1)", "TX-1", "#10b981", ["grp_local", "grp_showcall"], InputPreset.INTERCOM),
        ("House TD / Tech (TX-2)", "TX-2", "#14b8a6", ["grp_local", "grp_showcall"], InputPreset.INTERCOM),
        ("House Audio / FOH (TX-3)", "TX-3", "#8b5cf6", ["grp_local", "grp_audio"], InputPreset.SPEECH_OVER_MUSIC),
        ("House Camera / Video (TX-4)", "TX-4", "#f43f5e", ["grp_local", "grp_video"], InputPreset.INTERCOM),
        ("House Lighting / GFX (TX-5)", "TX-5", "#fb923c", ["grp_local"], InputPreset.INTERCOM),
        ("House Stage Manager (TX-6)", "TX-6", "#facc15", ["grp_local"], InputPreset.SPEECH_OVER_MUSIC),
        ("Aux / Spare 3 (TX-7)", "TX-7", "#94a3b8", ["grp_local"], InputPreset.INTERCOM),
        ("Aux / Spare 4 (TX-8)", "TX-8", "#94a3b8", ["grp_local"], InputPreset.INTERCOM),
    ]

    channels: list[ChannelConfig] = [build_operator_mic_channel()]
    for idx, (name, short, color, gids, preset) in enumerate(rx_specs, start=1):
        channels.append(
            ChannelConfig(
                id=f"ch_rx_{idx}",
                index=idx,
                name=name,
                short_label=short,
                color=color,
                direction=Direction.RX_OVERSEAS,
                physical_input=idx,
                enabled=(idx <= 6),  # Port A~F active per photo, G~H ready
                preset=preset,
                source_lang="en",
                target_langs=["ko"],
                group_ids=gids,
            )
        )
    for offset, (name, short, color, gids, preset) in enumerate(tx_specs, start=1):
        idx = 8 + offset
        channels.append(
            ChannelConfig(
                id=f"ch_tx_{offset}",
                index=idx,
                name=name,
                short_label=short,
                color=color,
                direction=Direction.TX_LOCAL,
                physical_input=idx,
                enabled=(offset <= 6),
                preset=preset,
                source_lang="ko",
                target_langs=["en"],
                group_ids=gids,
            )
        )

    glossary = [
        GlossaryEntry(id="gls_1", wrong="clear come", correct="Clear-Com", note="인터컴 브랜드"),
        GlossaryEntry(id="gls_2", wrong="클리어 컴", correct="Clear-Com", note="인터컴 브랜드"),
        GlossaryEntry(id="gls_3", wrong="lawn", correct="LAON", note="라온 인터컴"),
        GlossaryEntry(id="gls_4", wrong="라온", correct="LAON", note="라온 인터컴"),
        GlossaryEntry(id="gls_5", wrong="digi co", correct="DiGiCo", note="오디오 콘솔"),
        GlossaryEntry(id="gls_6", wrong="q lab", correct="QLab", note="쇼 컨트롤"),
        GlossaryEntry(id="gls_7", wrong="f o h", correct="FOH", note="Front of House"),
        GlossaryEntry(id="gls_8", wrong="i f b", correct="IFB", note="인이어 리턴"),
        GlossaryEntry(id="gls_9", wrong="stand by", correct="Standby", emoji="🟡", note="큐 대기"),
        GlossaryEntry(id="gls_10", wrong="lower 3rd", correct="Lower Third", note="자막 바"),
    ]

    osc_targets = [
        OSCTarget(
            id="osc_companion_go",
            name="Bitfocus Companion — GO Button",
            host="127.0.0.1",
            port=12321,
            address="/press/bank/1/1",
            args=[],
            enabled=False,
        ),
        OSCTarget(
            id="osc_digico_macro",
            name="DiGiCo Console — Snapshot Next",
            host="192.168.1.50",
            port=8000,
            address="/Snapshots/Fire_Next",
            args=[1],
            enabled=False,
        ),
        OSCTarget(
            id="osc_qlab_go",
            name="QLab — Workspace GO",
            host="127.0.0.1",
            port=53000,
            address="/go",
            args=[],
            enabled=False,
        ),
    ]

    midi_targets = [
        MIDITarget(
            id="midi_cue_go",
            name="MIDI Cue GO (Ch1 Note 60)",
            port_name="",
            msg_type="note_on",
            channel=0,
            note_or_cc=60,
            value=127,
            enabled=False,
        )
    ]

    rules = [
        AutomationRule(
            id="rule_standby",
            name="Standby Cue 감지",
            pattern=r"\b(standby|stand by|스탠바이|대기)\b",
            is_regex=True,
            highlight_color="#f59e0b",
            emoji="🟡",
            cue_state="STANDBY",
            cooldown_sec=2.0,
        ),
        AutomationRule(
            id="rule_go",
            name="GO! 큐 실행 감지",
            pattern=r"\b(go|take|큐 고|고!)\b",
            is_regex=True,
            highlight_color="#22c55e",
            emoji="🟢",
            cue_state="GO",
            cooldown_sec=1.5,
            osc_target_ids=["osc_companion_go"],
        ),
        AutomationRule(
            id="rule_hold",
            name="HOLD / 긴급 중단 경고",
            pattern=r"\b(hold|abort|emergency|stop everything|홀드|긴급|중단)\b",
            is_regex=True,
            highlight_color="#ef4444",
            emoji="🚨",
            cue_state="HOLD",
            trigger_call=True,
            call_target="ALL",
            cooldown_sec=4.0,
        ),
    ]

    return AppConfig(
        session_name="CommsHub — Live Intercom Session",
        channels=channels,
        groups=groups,
        glossary=glossary,
        osc_targets=osc_targets,
        midi_targets=midi_targets,
        rules=rules,
        ai=AIConfig(),
        audio=AudioEngineConfig(),
        control=ControlIOConfig(),
    )


class ConfigManager:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or CONFIG_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.config: AppConfig = self.load()

    def load(self) -> AppConfig:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                cfg = AppConfig.model_validate(raw)
                # Auto-migrate: ensure dedicated OP-MIC channel exists outside 8x8
                if not any(c.id == OPERATOR_MIC_CHANNEL_ID for c in cfg.channels):
                    cfg.channels.insert(0, build_operator_mic_channel())
                    self.save(cfg)
                return cfg
            except Exception:
                pass
        cfg = build_default_config()
        self.save(cfg)
        return cfg

    def save(self, cfg: Optional[AppConfig] = None) -> AppConfig:
        if cfg is not None:
            self.config = cfg
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            self.config.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return self.config
