"""输入预处理：格式嗅探、图像归一化、PDF 分页渲染。

归一化逻辑与官方 evaluation_pipeline/cropping.py 的 fit_image 保持一致
（长边缩放到 max_edge，LANCZOS），PDF 逐页按 dpi 渲染后再走同一条路径。
"""

from __future__ import annotations

import io
from typing import Iterator

from PIL import Image, ImageOps


class InputError(RuntimeError):
    """输入无法处理时抛出，消息面向最终用户。"""


def sniff_kind(raw: bytes) -> str:
    if raw[:5] == b"%PDF-" or raw[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            probe.verify()
        return "image"
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"无法识别文件类型（既不是 PDF 也不是常见图片）：{exc}") from exc


def prepare_image(raw: bytes, max_edge: int) -> bytes:
    """EXIF 校正 + 转 RGB + 等比缩放，输出 PNG 字节。"""
    try:
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"图片解码失败，可能已损坏或格式不支持：{exc}") from exc

    if max(image.size) > max_edge:
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def pdf_page_count(raw: bytes) -> int:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover
        raise InputError("服务端缺少 PDF 渲染组件 pypdfium2") from exc
    try:
        pdf = pdfium.PdfDocument(raw)
        return len(pdf)
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"PDF 打开失败，可能加密或已损坏：{exc}") from exc


def iter_pdf_pages(raw: bytes, dpi: int, max_pages: int) -> Iterator[tuple[int, bytes]]:
    """按页产出 (页码, PNG 字节)。页码从 1 开始。"""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover
        raise InputError("服务端缺少 PDF 渲染组件 pypdfium2") from exc

    try:
        pdf = pdfium.PdfDocument(raw)
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"PDF 打开失败，可能加密或已损坏：{exc}") from exc

    total = min(len(pdf), max_pages)
    scale = dpi / 72.0
    try:
        for index in range(total):
            page = pdf[index]
            try:
                bitmap = page.render(scale=scale)
                image = bitmap.to_pil().convert("RGB")
            except Exception as exc:  # noqa: BLE001
                raise InputError(f"第 {index + 1} 页渲染失败：{exc}") from exc
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            yield index + 1, buffer.getvalue()
            del bitmap, image
    finally:
        pdf.close()
