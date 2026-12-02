"""FastAPI 入口：GUI + REST API + MCP 三合一，单端口 8787。"""

from __future__ import annotations

import json
import time
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path

import base64

import anyio
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config
from .jobs import JobRunner, JobStore, job_to_dict
from .mcp_server import mcp
from .runtime import get_engine

STATIC_DIR = Path(__file__).resolve().parent / "static"
STARTED_AT = time.time()
store: JobStore | None = None
runner: JobRunner | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global store, runner
    config.ensure_dirs()
    store = JobStore(config.DATA_DIR / "jobs.db")
    store.reset_running()
    runner = JobRunner(get_engine(), store)
    app.state.engine = get_engine()
    async with mcp.session_manager.run():
        yield
    runner.shutdown()


app = FastAPI(title=config.APP_NAME, version=config.VERSION, lifespan=lifespan, docs_url="/api/docs",
              openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

MCP_APP = mcp.streamable_http_app()

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/mcp", MCP_APP)


@app.middleware("http")
async def mcp_path_compat(request, call_next):
    """让 /mcp 与 /mcp/ 都直接命中，避免 307 跳转导致部分客户端丢请求体。"""
    if request.scope.get("path") == "/mcp":
        request.scope["path"] = "/mcp/"
        request.scope["raw_path"] = b"/mcp/"
    return await call_next(request)


def _get_store() -> JobStore:
    if store is None:
        raise HTTPException(status_code=503, detail="服务正在启动，请稍候")
    return store


def _get_runner() -> JobRunner:
    if runner is None:
        raise HTTPException(status_code=503, detail="服务正在启动，请稍候")
    return runner


async def _read_upload(file: UploadFile) -> bytes:
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise HTTPException(status_code=413,
                                detail=f"文件超过 {config.MAX_UPLOAD_MB}MB 上限")
        chunks.append(chunk)
    if not size:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    return b"".join(chunks)


def _parse_fields(raw: str) -> list[str] | None:
    if not raw:
        return None
    items = [part.strip() for part in raw.replace("，", ",").replace("\n", ",").split(",")]
    return [item for item in items if item] or None


def _clamp(value: int, default: int, low: int, high: int) -> int:
    if not value:
        return default
    return max(low, min(int(value), high))


# ---------------------------------------------------------------- 页面
@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# ---------------------------------------------------------------- 状态
@app.get("/api/health")
def health() -> JSONResponse:
    engine = get_engine()
    status = engine.health()
    payload = {
        "service": config.APP_NAME,
        "version": config.VERSION,
        "ready": status.get("ready", False),
        "model": status.get("model"),
        "error": status.get("error", ""),
        "uptime_s": int(time.time() - STARTED_AT),
        "queue": _get_runner().pending if runner else 0,
        "concurrency": config.INFERENCE_CONCURRENCY,
    }
    return JSONResponse(payload, status_code=200 if payload["ready"] else 503)


@app.get("/api/info")
def info(request: Request) -> dict:
    base = str(request.base_url).rstrip("/")
    return {
        "service": config.APP_NAME,
        "version": config.VERSION,
        "endpoints": {
            "gui": base + "/",
            "rest_sync": base + "/api/ocr",
            "rest_json": base + "/api/v1/ocr",
            "rest_async": base + "/api/tasks",
            "mcp": base + "/mcp",
            "openapi": base + "/api/docs",
        },
        "limits": {
            "max_upload_mb": config.MAX_UPLOAD_MB,
            "max_pages": config.PDF_MAX_PAGES,
            "max_image_edge": config.MAX_IMAGE_EDGE,
            "max_tokens": config.MAX_TOKENS,
            "max_tokens_limit": config.MAX_TOKENS_LIMIT,
        },
        "tasks": ["document", "kie", "vqa"],
    }


# ---------------------------------------------------------------- 同步识别
@app.post("/api/ocr")
async def ocr_once(
    file: UploadFile = File(...),
    task: str = Form("document"),
    fields: str = Form(""),
    question: str = Form(""),
    max_tokens: int = Form(0),
    dpi: int = Form(0),
    max_pages: int = Form(0),
) -> dict:
    raw = await _read_upload(file)
    engine = get_engine()
    started = time.monotonic()
    try:
        # engine.run() 逐页执行阻塞 HTTP 推理；async 端点必须移出事件循环，
        # 否则长文档会卡住健康检查、任务轮询、GUI 与 MCP。
        # engine.run() 逐页执行阻塞 HTTP 推理；async 端点必须移出事件循环，
        # 否则长文档会卡住健康检查、任务轮询、GUI 与 MCP。
        result = await anyio.to_thread.run_sync(lambda: engine.run(
            raw,
            task=task,
            fields=_parse_fields(fields),
            question=question,
            max_tokens=_clamp(max_tokens, config.MAX_TOKENS, 64, config.MAX_TOKENS_LIMIT),
            dpi=_clamp(dpi, config.PDF_DPI, 72, 300),
            max_pages=_clamp(max_pages, config.PDF_MAX_PAGES, 1, config.PDF_MAX_PAGES),
            filename=file.filename or "upload",
        ))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "filename": result.filename,
        "task": task,
        "kind": result.kind,
        "content": result.content,
        "pages": result.pages,
        "warnings": result.warnings,
        "usage": result.usage,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# ---------------------------------------------------------------- JSON 识别（Agent / 脚本友好）
class OcrRequest(BaseModel):
    image_base64: str = Field("", description="图片 base64 或 data URL")
    pdf_base64: str = Field("", description="PDF base64 或 data URL")
    task: str = Field("document", description="document | kie | vqa")
    fields: list[str] | None = Field(None, description="kie 任务的字段列表")
    question: str = Field("", description="vqa 任务的问题")
    max_tokens: int = 0
    dpi: int = 0
    max_pages: int = 0


def _decode(value: str, kind: str) -> bytes:
    if not value:
        raise HTTPException(status_code=400, detail=f"需要提供 {kind}_base64")
    raw = value.split(",", 1)[-1] if value.startswith("data:") else value
    try:
        return base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{kind}_base64 无法解码：{exc}") from exc


@app.post("/api/v1/ocr")
def ocr_json(payload: OcrRequest) -> dict:
    if payload.image_base64 and payload.pdf_base64:
        raise HTTPException(status_code=400, detail="image_base64 与 pdf_base64 只能二选一")
    raw = _decode(payload.pdf_base64, "pdf") if payload.pdf_base64 else _decode(payload.image_base64, "image")
    started = time.monotonic()
    try:
        result = get_engine().run(
            raw,
            task=payload.task,
            fields=payload.fields,
            question=payload.question,
            max_tokens=_clamp(payload.max_tokens, config.MAX_TOKENS, 64, config.MAX_TOKENS_LIMIT),
            dpi=_clamp(payload.dpi, config.PDF_DPI, 72, 300),
            max_pages=_clamp(payload.max_pages, config.PDF_MAX_PAGES, 1, config.PDF_MAX_PAGES),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "task": payload.task,
        "kind": result.kind,
        "content": result.content,
        "pages": result.pages,
        "warnings": result.warnings,
        "usage": result.usage,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# ---------------------------------------------------------------- 异步任务
@app.post("/api/tasks")
async def create_tasks(
    files: list[UploadFile] = File(...),
    task: str = Form("document"),
    fields: str = Form(""),
    question: str = Form(""),
    max_tokens: int = Form(0),
    dpi: int = Form(0),
    max_pages: int = Form(0),
) -> dict:
    job_runner = _get_runner()
    if job_runner.pending >= config.QUEUE_LIMIT:
        raise HTTPException(status_code=429, detail="任务队列已满，请稍后再提交")
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一个文件")

    ids: list[dict] = []
    for file in files:
        raw = await _read_upload(file)
        job_id = job_runner.submit(
            filename=file.filename or "upload",
            raw=raw,
            task=task,
            fields=_parse_fields(fields),
            question=question,
            max_tokens=_clamp(max_tokens, config.MAX_TOKENS, 64, config.MAX_TOKENS_LIMIT),
            dpi=_clamp(dpi, config.PDF_DPI, 72, 300),
            max_pages=_clamp(max_pages, config.PDF_MAX_PAGES, 1, config.PDF_MAX_PAGES),
        )
        ids.append({"id": job_id, "filename": file.filename or "upload"})
    return {"tasks": ids}


@app.get("/api/tasks/{job_id}")
def get_task(job_id: str, include_content: bool = True) -> dict:
    job = _get_store().get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在或已清理")
    return job_to_dict(job, include_content=include_content)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict:
    return {"deleted": _get_store().delete(job_id)}


@app.get("/api/history")
def history(limit: int = 30, include_content: bool = False) -> list[dict]:
    jobs = _get_store().list(limit=max(1, min(limit, 200)))
    return [job_to_dict(job, include_content=include_content) for job in jobs]


@app.delete("/api/history")
def clear_history() -> dict:
    return {"deleted": _get_store().clear()}


@app.get("/api/tasks/{job_id}/download")
def download(job_id: str, fmt: str = "md") -> Response:
    job = _get_store().get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在或已清理")
    if job.status != "done":
        raise HTTPException(status_code=409, detail="任务尚未完成")

    fmt = fmt.lower()
    if fmt in {"json", "md"} and job.kind != "json" and fmt == "json":
        content = json.dumps({"content": job.content}, ensure_ascii=False, indent=2)
        media, suffix = "application/json; charset=utf-8", ".json"
    elif job.kind == "json":
        content = job.content
        media, suffix = ("application/json; charset=utf-8", ".json") if fmt == "json" else (
            "text/markdown; charset=utf-8", ".md")
    elif job.kind == "answer":
        content = job.content
        media, suffix = ("text/markdown; charset=utf-8", ".md") if fmt != "txt" else (
            "text/plain; charset=utf-8", ".txt")
    else:
        content = job.content
        media, suffix = "text/markdown; charset=utf-8", ".md"

    stem = job.filename.rsplit(".", 1)[0] or "result"
    name = f"{stem}{suffix}"
    disposition = "attachment; filename*=UTF-8''" + urllib.parse.quote(name)
    return Response(content=content, media_type=media,
                    headers={"Content-Disposition": disposition})
