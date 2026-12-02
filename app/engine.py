"""推理层：对接 OpenAI 兼容后端（llama.cpp / Ollama / vLLM 均可）。

提示词、解码参数、后处理均对齐官方 skills/xiaomi-ocr 实现，避免"看着能跑、
结果和官方差一截"的问题。
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from . import config
from .preprocess import iter_pdf_pages, pdf_page_count, prepare_image, sniff_kind
from vendor.xiaomi_ocr.postprocess.document import finalize_document

PROMPTS = {
    "document": (
        "Extract all information from the main body of the document image and represent it "
        "in markdown format, ignoring headers and footers. Tables should be expressed in OTSL "
        "format, formulas in the document should be represented using LATEX format, and the "
        "parsing should be organized according to the reading order."
    ),
    "text": "Extract the text in the image.",
}


class EngineError(RuntimeError):
    """推理失败，消息可直接展示给用户。"""


class TruncatedError(EngineError):
    """输出被 max_tokens 截断。"""


@dataclass
class OcrResult:
    kind: str  # markdown | json | answer
    content: str
    filename: str = ""
    pages: int = 1
    usage: dict = field(default_factory=dict)
    elapsed_ms: int = 0
    warnings: list[str] = field(default_factory=list)

    def export_text(self) -> str:
        return self.content


def schema_prompt(fields: list[str] | None) -> str:
    """官方 KIE 提示词。"""
    if not fields:
        return (
            "Extract the key information from the document image as a JSON object. "
            "Use concise field names. Return JSON only; use an empty string for missing values."
        )
    schema = {str(f).strip(): "" for f in fields if str(f).strip()}
    return (
        "Extract key information in the image\n\n"
        "Please output the key information in JSON format according to the following schema:\n"
        + json.dumps(schema, ensure_ascii=False, indent=4)
    )


class OcrEngine:
    def __init__(self) -> None:
        self.url = config.BACKEND_URL
        self.model = config.BACKEND_MODEL
        self._slots = threading.BoundedSemaphore(config.INFERENCE_CONCURRENCY)

    # ---------------- 基础 HTTP ----------------
    def _request(self, path: str, payload: dict | None = None) -> dict:
        url = self.url + path
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if config.BACKEND_API_KEY:
            headers["Authorization"] = f"Bearer {config.BACKEND_API_KEY}"
        request = urllib.request.Request(url, data=data, headers=headers,
                                         method="GET" if payload is None else "POST")
        try:
            with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            lowered = body.lower()
            if "context" in lowered and ("maximum" in lowered or "length" in lowered):
                raise TruncatedError(
                    "输入图像加提示词已超出模型上下文，请降低图片分辨率（OCR_MAX_IMAGE_EDGE）"
                    "或调小 max_tokens。"
                ) from exc
            if exc.code == 404:
                raise EngineError(
                    f"推理后端找不到接口 {url}，请确认 OCR_BACKEND_URL 是否正确。"
                ) from exc
            raise EngineError(f"推理后端返回 HTTP {exc.code}：{body[:300]}") from exc
        except urllib.error.URLError as exc:
            raise EngineError(
                f"连不上本地推理服务（{self.url}）：{exc.reason}。请检查模型是否已加载完成。"
            ) from exc
        except TimeoutError as exc:
            raise EngineError(
                f"推理超时（{config.REQUEST_TIMEOUT}s）。CPU 上处理长文档请调大 OCR_REQUEST_TIMEOUT，"
                "或降低 DPI / 图片长边。"
            ) from exc

    def health(self) -> dict:
        try:
            data = self._request("/models")
        except Exception as exc:  # noqa: BLE001
            return {"ready": False, "model": self.model, "error": str(exc)}
        models = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
        ready = bool(models)
        return {
            "ready": ready,
            "model": self.model,
            "available_models": models,
            "error": "" if ready else "推理后端已启动但未加载任何模型",
        }

    # ---------------- 单次推理 ----------------
    def _chat(self, png: bytes, prompt: str, max_tokens: int, temperature: float = 0.0) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,"
                                          + base64.b64encode(png).decode("ascii")},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": 0.8,
            "presence_penalty": 0.0,
            "repetition_penalty": 1.0,
        }
        if config.THINKING_HINT:
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        with self._slots:
            data = self._request("/chat/completions", payload)

        try:
            choice = data["choices"][0]
            message = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise EngineError(f"推理后端返回结构异常：{str(data)[:200]}") from exc

        if isinstance(message, list):
            message = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in message
            )
        text = str(message or "").strip()
        if not text:
            raise EngineError("模型返回了空内容，请重试或换一张更清晰的图片。")

        usage = data.get("usage") or {}
        finish_reason = (choice.get("finish_reason") or "").lower()
        return {"text": text, "usage": usage, "finish_reason": finish_reason}

    def _chat_with_budget(self, png: bytes, prompt: str, budget: int,
                          temperature: float = 0.0) -> tuple[str, dict, str]:
        """截断时自动扩大预算重试一次；仍不够则保留内容并给出警告。"""
        budget = max(1, min(budget, config.MAX_TOKENS_LIMIT))
        try:
            first = self._chat(png, prompt, budget, temperature)
        except TruncatedError:
            raise
        if first["finish_reason"] != "length":
            return first["text"], first["usage"], ""

        bigger = min(budget * 2, config.MAX_TOKENS_LIMIT)
        if bigger <= budget:
            return first["text"], first["usage"], (
                f"输出达到 {budget} tokens 上限，内容可能不完整；已在服务上限 "
                f"（{config.MAX_TOKENS_LIMIT}）内无法继续扩大。"
            )
        second = self._chat(png, prompt, bigger, temperature)
        if second["finish_reason"] != "length":
            return second["text"], second["usage"], ""
        return second["text"], second["usage"], (
            f"输出仍达到 {bigger} tokens 上限，页面可能过长；建议拆分页面或提高 OCR_MAX_TOKENS_LIMIT。"
        )

    # ---------------- 任务 ----------------
    def run_image(self, raw: bytes, *, task: str = "document", fields: list[str] | None = None,
                  question: str = "", max_tokens: int | None = None,
                  filename: str = "") -> OcrResult:
        task = (task or "document").lower()
        if task not in {"document", "kie", "vqa"}:
            raise EngineError("task 只支持 document / kie / vqa")

        started = time.monotonic()
        png = prepare_image(raw, config.MAX_IMAGE_EDGE)
        budget = max_tokens or config.MAX_TOKENS
        warnings: list[str] = []

        if task == "kie":
            text, usage, warn = self._chat_with_budget(png, schema_prompt(fields), budget)
            if warn:
                warnings.append(warn)
            result = _parse_kie(text, warnings)
            return OcrResult(kind="json", content=result, filename=filename, usage=usage,
                             elapsed_ms=int((time.monotonic() - started) * 1000),
                             warnings=warnings)

        if task == "vqa":
            if not question.strip():
                raise EngineError("文档问答需要提供问题内容。")
            prompt = question.strip() + "\nAnswer the question using a single word or phrase."
            text, usage, warn = self._chat_with_budget(png, prompt, config.VQA_MAX_TOKENS)
            if warn:
                warnings.append(warn)
            return OcrResult(kind="answer", content=text, filename=filename, usage=usage,
                             elapsed_ms=int((time.monotonic() - started) * 1000),
                             warnings=warnings)

        text, usage, warn = self._chat_with_budget(png, PROMPTS["document"], budget)
        if warn:
            warnings.append(warn)
        return OcrResult(kind="markdown", content=finalize_document(text), filename=filename,
                         usage=usage, elapsed_ms=int((time.monotonic() - started) * 1000),
                         warnings=warnings)

    def run_pdf(self, raw: bytes, *, task: str = "document", fields: list[str] | None = None,
                question: str = "", max_tokens: int | None = None, dpi: int | None = None,
                max_pages: int | None = None, filename: str = "",
                on_progress: Callable[[int, int], None] | None = None) -> OcrResult:
        if task != "document":
            raise EngineError("PDF 目前只支持整篇文档解析；字段抽取与问答请上传单页图片。")

        total_pages = page_count_safe(raw)
        limit = min(max_pages or config.PDF_MAX_PAGES, config.PDF_MAX_PAGES)
        if total_pages > limit:
            note = f"PDF 共 {total_pages} 页，本次只处理前 {limit} 页。"
        else:
            note = ""

        started = time.monotonic()
        chunks: list[str] = []
        warnings: list[str] = [note] if note else []
        usage_total: dict = {}
        budget = max_tokens or config.MAX_TOKENS

        processed = 0
        for index, png in iter_pdf_pages(raw, dpi or config.PDF_DPI, limit):
            try:
                text, usage, warn = self._chat_with_budget(
                    png, PROMPTS["document"], budget
                )
            except EngineError as exc:
                warnings.append(f"第 {index} 页失败：{exc}")
                chunks.append(f"<!-- page {index}: failed -->\n")
            else:
                chunks.append(f"<!-- page {index} -->\n{finalize_document(text)}")
                _merge_usage(usage_total, usage)
                if warn:
                    warnings.append(f"第 {index} 页：{warn}")
            processed = index
            if on_progress:
                on_progress(index, min(total_pages, limit))

        content = "\n\n".join(chunks).strip()
        return OcrResult(kind="markdown", content=content, filename=filename,
                         pages=processed, usage=usage_total,
                         elapsed_ms=int((time.monotonic() - started) * 1000),
                         warnings=warnings)

    def run(self, raw: bytes, **kwargs) -> OcrResult:
        if sniff_kind(raw) == "pdf":
            return self.run_pdf(raw, **kwargs)
        kwargs.pop("dpi", None)
        kwargs.pop("max_pages", None)
        kwargs.pop("on_progress", None)
        return self.run_image(raw, **kwargs)


def page_count_safe(raw: bytes) -> int:
    return pdf_page_count(raw)


def _parse_kie(text: str, warnings: list[str]) -> str:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        warnings.append("模型输出中没有找到 JSON，已原样返回。")
        return text
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        warnings.append("模型输出的 JSON 无法解析，已原样返回。")
        return text
    return json.dumps(data, ensure_ascii=False, indent=2)


def _merge_usage(total: dict, usage: dict) -> None:
    for key, value in (usage or {}).items():
        if isinstance(value, (int, float)):
            total[key] = total.get(key, 0) + value
        else:
            total[key] = value
