"""MCP 服务：让 Agent（Claude Code / Cursor / Dify / 自研）直接调用 OCR 能力。

传输方式为 Streamable HTTP，挂载在 /mcp。工具名与官方 Skill 保持一致
（ocr_image / ocr_pdf / kie_image / vqa_image），便于复用官方提示词。
"""

from __future__ import annotations

import base64
import io
import time
import urllib.parse
import urllib.request
from typing import Annotated

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

from . import config
from .engine import EngineError
from .runtime import get_engine

mcp = FastMCP(
    "xiaomi-ocr",
    instructions=(
        "Xiaomi-OCR-0 文档解析服务。整页图片或 PDF 转 Markdown（表格转 HTML、公式转 LaTeX）；"
        "kie_image 抽取字段为 JSON；vqa_image 针对文档图片回答问题。"
        "印刷体规整文档直接用 ocr_image；手写、书法、场景文字建议也走整页模式。"
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    # 内网按 IP/域名直连，关闭 Host 白名单校验，否则会返回 421
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

_engine = get_engine()


def _decode_base64(value: str, kind: str) -> bytes:
    if not value:
        raise ValueError(f"需要提供 {kind}_base64")
    payload = value.split(",", 1)[-1] if value.startswith("data:") else value
    try:
        return base64.b64decode(payload, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{kind} 的 base64 无法解码：{exc}") from exc


def _fetch_url(url: str) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("image_url 只支持 http/https")
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"远端文件超过 {config.MAX_UPLOAD_MB}MB 限制")
    return data


def _image_bytes(image_base64: str, image_url: str) -> bytes:
    return _decode_base64(image_base64, "image") if image_base64 else _fetch_url(image_url)


async def _run(coro_fn, *args, **kwargs):
    return await anyio.to_thread.run_sync(lambda: coro_fn(*args, **kwargs))


@mcp.tool()
async def ocr_image(
    image_base64: Annotated[str, Field(description="图片的 base64 或 data URL；与 image_url 二选一")] = "",
    image_url: Annotated[str, Field(description="图片的 http(s) 地址；与 image_base64 二选一")] = "",
    max_tokens: Annotated[int, Field(description="单页最大输出 tokens，0 表示用服务默认值")] = 0,
) -> str:
    """把单张文档图片整页解析为 Markdown（表格为 HTML，公式为 LaTeX）。"""
    try:
        raw = _image_bytes(image_base64, image_url)
        result = await _run(_engine.run_image, raw, task="document",
                            max_tokens=max_tokens or None)
        return result.content
    except EngineError as exc:
        raise RuntimeError(str(exc)) from exc


@mcp.tool()
async def ocr_pdf(
    pdf_base64: Annotated[str, Field(description="PDF 文件的 base64 或 data URL")],
    max_tokens: Annotated[int, Field(description="每页最大输出 tokens，0 表示用服务默认值")] = 0,
    dpi: Annotated[int, Field(description="渲染 DPI，默认 150；表格密集可提到 200")] = 0,
    max_pages: Annotated[int, Field(description="最多处理页数，0 表示用服务默认值")] = 0,
) -> str:
    """把 PDF 逐页解析为 Markdown，页间以 <!-- page N --> 标记分隔。"""
    try:
        raw = _decode_base64(pdf_base64, "pdf")
        result = await _run(_engine.run_pdf, raw, task="document",
                            max_tokens=max_tokens or None, dpi=dpi or None,
                            max_pages=max_pages or None)
        text = result.content
        if result.warnings:
            text += "\n\n<!-- 提示：" + "；".join(result.warnings) + " -->"
        return text
    except EngineError as exc:
        raise RuntimeError(str(exc)) from exc


@mcp.tool()
async def kie_image(
    image_base64: Annotated[str, Field(description="图片的 base64 或 data URL")] = "",
    image_url: Annotated[str, Field(description="图片的 http(s) 地址")] = "",
    fields: Annotated[list[str] | None, Field(description="需要抽取的字段名列表，留空则由模型自行决定")] = None,
    max_tokens: Annotated[int, Field(description="最大输出 tokens，0 表示用服务默认值")] = 0,
) -> str:
    """从发票、票据、卡证、表单中抽取关键字段，返回 JSON 字符串。"""
    try:
        raw = _image_bytes(image_base64, image_url)
        result = await _run(_engine.run_image, raw, task="kie", fields=fields,
                            max_tokens=max_tokens or None)
        return result.content
    except EngineError as exc:
        raise RuntimeError(str(exc)) from exc


@mcp.tool()
async def vqa_image(
    question: Annotated[str, Field(description="关于图片内容的问题，例如“发票总金额是多少？”")],
    image_base64: Annotated[str, Field(description="图片的 base64 或 data URL")] = "",
    image_url: Annotated[str, Field(description="图片的 http(s) 地址")] = "",
) -> str:
    """基于文档图片回答问题，答案要求简短（单词或短语）。"""
    try:
        raw = _image_bytes(image_base64, image_url)
        result = await _run(_engine.run_image, raw, task="vqa", question=question)
        return result.content
    except EngineError as exc:
        raise RuntimeError(str(exc)) from exc


@mcp.tool()
async def service_status() -> str:
    """查询推理后端是否就绪，以及当前配置（图片长边、并发、默认 tokens）。"""
    import json

    health = await _run(_engine.health)
    info = {
        "service": config.APP_NAME,
        "version": config.VERSION,
        "backend_url": config.BACKEND_URL,
        "model": health.get("model"),
        "ready": health.get("ready"),
        "error": health.get("error", ""),
        "max_image_edge": config.MAX_IMAGE_EDGE,
        "default_max_tokens": config.MAX_TOKENS,
        "concurrency": config.INFERENCE_CONCURRENCY,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return json.dumps(info, ensure_ascii=False, indent=2)
