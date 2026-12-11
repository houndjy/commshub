from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from models import AppConfig, AutomationRule, ChannelConfig

logger = logging.getLogger("intercom.cue")


@dataclass
class RuleEvalResult:
    matched_keywords: list[str] = field(default_factory=list)
    highlight_color: Optional[str] = None
    emojis: list[str] = field(default_factory=list)
    cue_state: Optional[str] = None
    trigger_call: bool = False
    call_target: str = "ALL"
    osc_target_ids: list[str] = field(default_factory=list)
    midi_target_ids: list[str] = field(default_factory=list)
    triggered_rule_names: list[str] = field(default_factory=list)


class CueAutomationEngine:
    """Evaluates ProdCom-style keywords, channel/group scopes, cooldowns, and Broadcast Standby->GO HUD states."""

    def __init__(self) -> None:
        self._last_fired: dict[str, float] = {}
        self.current_cue_state: Optional[str] = None
        self.current_cue_label: str = ""
        self.current_cue_channel: str = ""
        self.current_cue_updated_ms: int = 0

    def clear_cue(self) -> None:
        self.current_cue_state = None
        self.current_cue_label = ""
        self.current_cue_channel = ""
        self.current_cue_updated_ms = int(time.time() * 1000)

    def cue_status(self) -> dict:
        return {
            "state": self.current_cue_state,
            "label": self.current_cue_label,
            "channel": self.current_cue_channel,
            "updated_ms": self.current_cue_updated_ms,
        }

    def evaluate(
        self,
        text: str,
        translated_texts: dict[str, str],
        channel: Optional[ChannelConfig],
        cfg: AppConfig,
    ) -> RuleEvalResult:
        res = RuleEvalResult()
        if not text:
            return res
        combined = " ".join([text, *translated_texts.values()])
        now = time.monotonic()

        for rule in cfg.rules:
            if not rule.enabled or not rule.pattern.strip():
                continue
            if not self._matches_scope(rule, channel):
                continue

            matched = self._find_matches(rule, combined)
            if not matched:
                continue

            # Cooldown check
            last_t = self._last_fired.get(rule.id, 0.0)
            if (now - last_t) < rule.cooldown_sec:
                continue
            self._last_fired[rule.id] = now

            res.matched_keywords.extend(matched)
            res.triggered_rule_names.append(rule.name)
            if rule.highlight_color:
                res.highlight_color = rule.highlight_color
            if rule.emoji and rule.emoji not in res.emojis:
                res.emojis.append(rule.emoji)
            if rule.cue_state:
                if rule.cue_state == "CLEAR":
                    self.clear_cue()
                    res.cue_state = None
                else:
                    self.current_cue_state = rule.cue_state
                    self.current_cue_label = text[:80]
                    self.current_cue_channel = channel.name if channel else "System"
                    self.current_cue_updated_ms = int(time.time() * 1000)
                    res.cue_state = rule.cue_state
            if rule.trigger_call:
                res.trigger_call = True
                res.call_target = rule.call_target or "ALL"
            for oid in rule.osc_target_ids:
                if oid not in res.osc_target_ids:
                    res.osc_target_ids.append(oid)
            for mid in rule.midi_target_ids:
                if mid not in res.midi_target_ids:
                    res.midi_target_ids.append(mid)

        # Deduplicate matched keywords
        res.matched_keywords = list(dict.fromkeys(res.matched_keywords))
        return res

    @staticmethod
    def _matches_scope(rule: AutomationRule, channel: Optional[ChannelConfig]) -> bool:
        if not rule.channel_ids and not rule.group_ids:
            return True
        if channel is None:
            return False
        if rule.channel_ids and channel.id in rule.channel_ids:
            return True
        if rule.group_ids and any(g in rule.group_ids for g in channel.group_ids):
            return True
        return False

    @staticmethod
    def _find_matches(rule: AutomationRule, text: str) -> list[str]:
        found: list[str] = []
        if rule.is_regex:
            try:
                for m in re.finditer(rule.pattern, text, re.IGNORECASE):
                    found.append(m.group(0))
            except re.error:
                return []
        else:
            for kw in [k.strip() for k in rule.pattern.split(",") if k.strip()]:
                if re.search(re.escape(kw), text, re.IGNORECASE):
                    found.append(kw)
        return found
