# Agent 接入指南

服务同时提供 **MCP（推荐）** 与 **REST** 两种调用方式，都指向同一个实例，无需额外部署。
本服务无鉴权，只在内网暴露即可。

## 一、MCP 接入

- 端点：`http://<host>:8787/mcp`
- 传输：Streamable HTTP（stateless，无会话状态，可多客户端同时连）
- 工具：

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `ocr_image` | 单张文档图 → Markdown | `image_base64` 或 `image_url`、`max_tokens` |
| `ocr_pdf` | PDF 逐页 → Markdown | `pdf_base64`、`dpi`、`max_pages`、`max_tokens` |
| `kie_image` | 抽字段 → JSON | `image_base64`/`image_url`、`fields`（字符串数组） |
| `vqa_image` | 文档问答 → 短答案 | `question` + 图片 |
| `service_status` | 后端是否就绪、当前限额 | 无 |

返回约定：`ocr_image` / `ocr_pdf` 直接返回 Markdown 文本（表格已是 HTML，公式已是 `$$…$$`）；
`kie_image` 返回 JSON 字符串；`vqa_image` 返回一句短语。失败时返回 `isError` 和中文原因。

### Claude Code

```bash
claude mcp add xiaomi-ocr --transport http http://<host>:8787/mcp
```

### Cursor / 其他支持 HTTP MCP 的客户端

`mcp.json`：

```json
{
  "mcpServers": {
    "xiaomi-ocr": {
      "type": "http",
      "url": "http://<host>:8787/mcp"
    }
  }
}
```

### 只支持 stdio 的客户端（Claude Desktop 等）

用官方的 `mcp-remote` 桥接（需要在能联网的机器上装一次）：

```json
{
  "mcpServers": {
    "xiaomi-ocr": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://<host>:8787/mcp"]
    }
  }
}
```

### Dify / n8n / 低代码平台

- 有 MCP 节点：直接填 HTTP 端点 `http://<host>:8787/mcp`
- 只有 HTTP 节点：走下面的 REST，`multipart/form-data`，字段 `file` + `task`

## 二、REST 接入

### 2.1 multipart（脚本、表单最省事）

```bash
curl -F "file=@发票.jpg" -F "task=kie" -F "fields=发票号码,金额,销售方" \
  http://<host>:8787/api/ocr
```

| 字段 | 说明 |
|---|---|
| `file` | 图片或 PDF |
| `task` | `document` / `kie` / `vqa` |
| `fields` | `kie` 用，中英文逗号分隔 |
| `question` | `vqa` 用 |
| `max_tokens` / `dpi` / `max_pages` | 可选，0 表示用服务默认 |

响应：

```json
{
  "filename": "发票.jpg",
  "task": "kie",
  "kind": "json",
  "content": "{\"发票号码\": \"INV-2048\", ...}",
  "pages": 1,
  "warnings": [],
  "usage": {"prompt_tokens": 1520, "completion_tokens": 88},
  "elapsed_ms": 2140
}
```

### 2.2 JSON + base64（Agent 工具链更友好）

```bash
curl -X POST http://<host>:8787/api/v1/ocr \
  -H "Content-Type: application/json" \
  -d '{
    "image_base64": "<base64 或 data:image/png;base64,...>",
    "task": "vqa",
    "question": "这份合同的总金额是多少？"
  }'
```

PDF 用 `pdf_base64`。`image_base64` 与 `pdf_base64` 二选一。

### 2.3 异步批量

```bash
curl -F "files=@a.png" -F "files=@b.pdf" http://<host>:8787/api/tasks
# => {"tasks":[{"id":"9f3c...","filename":"a.png"}, ...]}

curl http://<host>:8787/api/tasks/9f3c...            # 状态 + 内容
curl "http://<host>:8787/api/tasks/9f3c.../download?fmt=md"   # 下载
curl http://<host>:8787/api/history?limit=20         # 历史
```

### 2.4 Python 示例

```python
import base64, json, urllib.request

def ocr(path: str, task: str = "document", **extra) -> dict:
    data = base64.b64encode(open(path, "rb").read()).decode()
    key = "pdf_base64" if path.lower().endswith(".pdf") else "image_base64"
    payload = json.dumps({"task": task, key: data, **extra}).encode()
    req = urllib.request.Request(
        "http://10.0.0.10:8787/api/v1/ocr",
        data=payload, headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.load(resp)

result = ocr("invoice.png", task="kie", fields=["发票号码", "金额"])
print(result["content"])
```

## 三、写 Agent 提示词的建议

1. **先判断文档类型**：印刷体发票、报表、合同 → `ocr_image`（整页）；手写、书法、古籍、截图 → 也用整页，但提示模型注意阅读顺序。
2. **表格交给后处理**：模型输出 OTSL，本服务已转 HTML，别让 Agent 再要求"用管道符画表格"。
3. **公式是 LaTeX**：下游若渲染 Markdown，需要支持 `$$…$$` 的渲染器（Typora、Obsidian、KaTeX）。
4. **字段抽取给明确字段名**：`fields=["发票代码","发票号码","开票日期","金额","税额","销售方"]` 比"提取所有信息"稳定。
5. **问答只问一处**：`vqa_image` 返回短语，适合"金额是多少""有效期到哪天"，不适合跨页归纳。
6. **超长文档分两步**：先 `ocr_pdf` 拿全文 Markdown，再由你自己的 LLM 做摘要/抽取，不要指望 0.8B 一次搞定长文推理。

## 四、错误码

| 场景 | 表现 | 处理 |
|---|---|---|
| 服务未就绪 | `/api/health` 返回 503 | 等模型加载，`docker logs -f xiaomi-ocr` |
| 文件过大 | 413 | 调 `OCR_MAX_UPLOAD_MB` 或压缩图片 |
| 队列满 | 429 | 稍后重试，或调 `OCR_QUEUE_LIMIT` / 加实例 |
| 输出截断 | 200 + `warnings` 提示 | 调大 `max_tokens` 或拆页 |
| 图片过大/超上下文 | 422 + 中文说明 | 降低 `OCR_MAX_IMAGE_EDGE` 或 max_tokens |
| 页数超限 | 200 + `warnings` 说明只处理了前 N 页 | 调 `OCR_PDF_MAX_PAGES` |

> （注：部分内容由豆包 AI 生成）