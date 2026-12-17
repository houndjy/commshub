from __future__ import annotations

import logging
import time
from typing import Callable, Optional

logger = logging.getLogger("intercom.progress")

ProgressCallback = Callable[[int, str], None]


def download_hf_repo_with_progress(
    repo_id: str,
    on_progress: Optional[ProgressCallback] = None,
    allow_patterns: Optional[list[str]] = None,
) -> Optional[str]:
    """
    Pre-downloads a HuggingFace repo using snapshot_download while reporting
    smooth 0..85% byte-level progress via a custom tqdm class.
    Returns local snapshot directory path, or None if huggingface_hub is unavailable.
    """
    try:
        from huggingface_hub import snapshot_download
        from tqdm.auto import tqdm as base_tqdm
    except Exception as exc:
        logger.debug("HF progress pre-download skipped: %s", exc)
        return None

    state = {"last_emit": 0.0, "last_pct": -1}

    def _emit(pct: int, msg: str, force: bool = False) -> None:
        if not on_progress:
            return
        now = time.monotonic()
        if force or pct != state["last_pct"] and (now - state["last_emit"] >= 0.35 or pct >= 85):
            state["last_emit"] = now
            state["last_pct"] = pct
            try:
                on_progress(pct, msg)
            except Exception:
                pass

    class _CallbackTqdm(base_tqdm):
        def update(self, n: float = 1) -> Optional[bool]:
            res = super().update(n)
            try:
                total = float(self.total or 0)
                if total > 0:
                    ratio = min(1.0, max(0.0, float(self.n) / total))
                    pct = max(5, min(85, int(5 + ratio * 80)))
                    if total >= 1024 * 1024:
                        cur_mb = float(self.n) / (1024 * 1024)
                        tot_mb = total / (1024 * 1024)
                        desc = f"모델 다운로드 중 {int(ratio * 100)}% ({cur_mb:.0f} / {tot_mb:.0f} MB)"
                    else:
                        desc = f"모델 파일 확인 중 {int(ratio * 100)}% ({int(self.n)}/{int(total)})"
                    _emit(pct, desc)
            except Exception:
                pass
            return res

    _emit(2, "HuggingFace 모델 확인 중...", force=True)
    kwargs: dict = {"repo_id": repo_id, "tqdm_class": _CallbackTqdm}
    if allow_patterns:
        kwargs["allow_patterns"] = allow_patterns
    local_dir = snapshot_download(**kwargs)
    _emit(88, "다운로드 완료 · 메모리 로드 중...", force=True)
    return local_dir
