"""集中配置：所有参数均可通过环境变量覆盖，无需改动代码。"""

from __future__ import annotations

import os
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


APP_NAME = "Xiaomi-OCR-0 文档智能服务"
VERSION = "1.0.0"

# 数据与模型目录。容器内约定为 /data 与 /models，compose 里以卷挂载。
DATA_DIR = Path(os.environ.get("OCR_DATA_DIR", "/data"))
MODEL_DIR = Path(os.environ.get("OCR_MODEL_DIR", "/models"))

# 推理后端（OpenAI 兼容接口）。默认指向容器内 llama.cpp，换 vLLM/Ollama 只需改这一项。
BACKEND_URL = os.environ.get("OCR_BACKEND_URL", "http://127.0.0.1:8080/v1").rstrip("/")
BACKEND_MODEL = os.environ.get("OCR_MODEL_NAME", "xiaomi-ocr-0")
BACKEND_API_KEY = os.environ.get("OCR_BACKEND_API_KEY", "")
BACKEND_READY_TIMEOUT = _int("OCR_BACKEND_READY_TIMEOUT", 180)

# 图像与输出
MAX_IMAGE_EDGE = _int("OCR_MAX_IMAGE_EDGE", 2048)
MAX_TOKENS = _int("OCR_MAX_TOKENS", 4096)
MAX_TOKENS_LIMIT = _int("OCR_MAX_TOKENS_LIMIT", 8192)
VQA_MAX_TOKENS = _int("OCR_VQA_MAX_TOKENS", 1024)

# PDF
PDF_DPI = _int("OCR_PDF_DPI", 150)
PDF_MAX_PAGES = _int("OCR_PDF_MAX_PAGES", 50)

# 并发与任务
INFERENCE_CONCURRENCY = max(1, _int("OCR_CONCURRENCY", 2))
JOB_WORKERS = max(1, _int("OCR_JOB_WORKERS", 2))
QUEUE_LIMIT = _int("OCR_QUEUE_LIMIT", 20)
REQUEST_TIMEOUT = _int("OCR_REQUEST_TIMEOUT", 600)
MAX_UPLOAD_MB = _int("OCR_MAX_UPLOAD_MB", 80)
KEEP_JOBS = _int("OCR_KEEP_JOBS", 200)

# 是否透传 enable_thinking=False（多数后端会忽略未知字段，个别严格后端需关掉）
THINKING_HINT = os.environ.get("OCR_THINKING_HINT", "1") not in {"0", "false", "False"}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
