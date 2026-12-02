"""进程内单例：GUI、REST、MCP 共用同一个推理引擎与并发闸门。"""

from __future__ import annotations

import threading

from .engine import OcrEngine

_engine: OcrEngine | None = None
_lock = threading.Lock()


def get_engine() -> OcrEngine:
    global _engine
    if _engine is None:
        with _lock:
            if _engine is None:
                _engine = OcrEngine()
    return _engine
