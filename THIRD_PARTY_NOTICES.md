# 第三方组件与许可

## 模型

- **Xiaomi-OCR-0** — Xiaomi / SeerRay-Lab，Apache-2.0
  仓库：https://github.com/xiaomi-research/Xiaomi-OCR-0
  权重：https://huggingface.co/SeerRay-Lab/Xiaomi-OCR-0
- **GGUF 量化权重** — prithivMLmods/Xiaomi-OCR-0-GGUF（社区转换，Apache-2.0 继承）
  ModelScope：https://modelscope.cn/models/prithivMLmods/Xiaomi-OCR-0-GGUF
  HuggingFace 同源镜像：https://huggingface.co/prithivMLmods/Xiaomi-OCR-0-GGUF
  `scripts/fetch_models.sh` 默认从 ModelScope 下载（`MS_ENDPOINT` 可改镜像站）。
  官方明确说明未评测社区 GGUF 转换，官方 benchmark 分数只对原 BF16 权重成立。

## 代码

`vendor/xiaomi_ocr/postprocess/` 下的 `otsl.py`、`document.py` 来自
https://github.com/xiaomi-research/Xiaomi-OCR-0 的 `postprocess/` 目录，
仅调整了 import 路径（`from postprocess.otsl` → `from .otsl`），其余未改动，遵循 Apache-2.0。

原始版权归 Xiaomi / SeerRay-Lab 所有。如需查看许可证全文：
https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/main/LICENSE

## 运行时

- llama.cpp（MIT）— https://github.com/ggml-org/llama.cpp
- FastAPI（MIT）、Uvicorn（BSD）、Pillow（HPND）、pypdfium2（Apache-2.0/BSD-3）、
  MCP Python SDK（MIT）、Pydantic（MIT）
