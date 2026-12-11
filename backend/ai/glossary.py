from __future__ import annotations

import re
from dataclasses import dataclass

from models import GlossaryEntry


@dataclass
class GlossaryResult:
    corrected_text: str
    emojis: list[str]
    applied_terms: list[str]


class GlossaryEngine:
    """Applies Show-Term Dictionary corrections, ProdCom-style emoji tags, and STT prompt biasing."""

    @staticmethod
    def build_stt_prompt(entries: list[GlossaryEntry]) -> str:
        terms: list[str] = []
        seen: set[str] = set()
        for e in entries:
            if e.boost_stt and e.correct:
                key = e.correct.strip()
                if key and key.lower() not in seen:
                    seen.add(key.lower())
                    terms.append(key)
        if not terms:
            return "Clear-Com, LAON, DiGiCo, QLab, FOH, IFB, Standby, Cue, Camera, Tally."
        return "Broadcast intercom terms: " + ", ".join(terms[:60])

    @staticmethod
    def apply(text: str, entries: list[GlossaryEntry]) -> GlossaryResult:
        if not text:
            return GlossaryResult(corrected_text="", emojis=[], applied_terms=[])
        result = text
        emojis: list[str] = []
        applied: list[str] = []

        for e in entries:
            if not e.wrong:
                continue
            try:
                if e.is_regex:
                    pattern = re.compile(e.wrong, re.IGNORECASE)
                else:
                    pattern = re.compile(re.escape(e.wrong), re.IGNORECASE)
                if pattern.search(result):
                    result = pattern.sub(e.correct, result)
                    applied.append(e.correct)
                    if e.emoji and e.emoji not in emojis:
                        emojis.append(e.emoji)
            except re.error:
                continue

        return GlossaryResult(corrected_text=result.strip(), emojis=emojis, applied_terms=applied)
