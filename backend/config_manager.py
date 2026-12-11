from __future__ import annotations

import json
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

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "config.json"


OPERATOR_MIC_CHANNEL_ID = "ch_op_mic"


def build_operator_mic_channel() -> ChannelConfig:
    return ChannelConfig(
        id=OPERATOR_MIC_CHANNEL_ID,
        index=0,
        name="오퍼레이터 마이크 (OP)",
        short_label="OP-MIC",
        color="#f59e0b",
        direction=Direction.INTERNAL,
        physical_input=None,  # Uses dedicated operator_mic_device_index stream, never collides with 8x8 Ch 1!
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
    """Default 8/8 (16-channel) Clear-Com LQ-R4W8 ↔ LAON + dedicated Operator Mic configuration."""
    groups = [
        GroupConfig(id="grp_overseas", name="Overseas Clear-Com (RX)", color="#0ea5e9", description="해외 Clear-Com LQ-R4W8 수신 라인 (Port A~H Out)"),
        GroupConfig(id="grp_local", name="Internal LAON (TX)", color="#10b981", description="내부 LAON 무선 인터컴 송신 라인 (Port A~H In)"),
        GroupConfig(id="grp_showcall", name="Show Call / PD", color="#f59e0b", description="연출·기술감독 핵심 큐 라인"),
        GroupConfig(id="grp_audio", name="Audio / FOH", color="#a855f7", description="음향·FOH·모니터 엔지니어"),
        GroupConfig(id="grp_video", name="Camera / Video", color="#ec4899", description="카메라·스위처·비디오 엔지니어"),
    ]

    rx_specs = [
        ("Show Call (EN)", "CC-A", "#38bdf8", ["grp_overseas", "grp_showcall"], InputPreset.INTERCOM),
        ("Tech Director (EN)", "CC-B", "#0ea5e9", ["grp_overseas", "grp_showcall"], InputPreset.INTERCOM),
        ("Audio / FOH (EN)", "CC-C", "#a855f7", ["grp_overseas", "grp_audio"], InputPreset.SPEECH_OVER_MUSIC),
        ("Video / Cam (EN)", "CC-D", "#ec4899", ["grp_overseas", "grp_video"], InputPreset.INTERCOM),
        ("Lighting / GFX (EN)", "CC-E", "#f97316", ["grp_overseas"], InputPreset.INTERCOM),
        ("Stage / Floor (EN)", "CC-F", "#eab308", ["grp_overseas"], InputPreset.SPEECH_OVER_MUSIC),
        ("Aux / Spare G (EN)", "CC-G", "#64748b", ["grp_overseas"], InputPreset.INTERCOM),
        ("Aux / Spare H (EN)", "CC-H", "#64748b", ["grp_overseas"], InputPreset.INTERCOM),
    ]

    tx_specs = [
        ("국내 PD / 연출 (KR)", "LN-1", "#10b981", ["grp_local", "grp_showcall"], InputPreset.INTERCOM),
        ("국내 TD / 기술 (KR)", "LN-2", "#14b8a6", ["grp_local", "grp_showcall"], InputPreset.INTERCOM),
        ("국내 음향 FOH (KR)", "LN-3", "#8b5cf6", ["grp_local", "grp_audio"], InputPreset.SPEECH_OVER_MUSIC),
        ("국내 카메라 (KR)", "LN-4", "#f43f5e", ["grp_local", "grp_video"], InputPreset.INTERCOM),
        ("국내 조명/영상 (KR)", "LN-5", "#fb923c", ["grp_local"], InputPreset.INTERCOM),
        ("국내 무대감독 (KR)", "LN-6", "#facc15", ["grp_local"], InputPreset.SPEECH_OVER_MUSIC),
        ("LAON 4W(C) Spare", "LN-7", "#94a3b8", ["grp_local"], InputPreset.INTERCOM),
        ("LAON 4W(D) Spare", "LN-8", "#94a3b8", ["grp_local"], InputPreset.INTERCOM),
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
        session_name="Live Broadcast — Clear-Com LQ-R4W8 ↔ LAON",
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
