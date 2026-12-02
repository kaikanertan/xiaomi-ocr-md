"""测试用的假后端：模拟 llama.cpp 的 OpenAI 兼容接口，不加载真实模型。"""

from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DOC = """# 季度采购汇总

本节汇总 2026 年第三季度的采购情况，金额单位为万元。

<fcel>供应商<fcel>金额<fcel>占比<nl><fcel>甲公司<fcel>120.5<fcel>62%<nl><fcel>乙公司<fcel>73.2<fcel>38%<nl>

公式校验：能量关系为 \\[E = mc^2\\] ，请核对口径。
"""

KIE = '{"发票号码": "INV-2048", "开票日期": "2026-10-01", "金额": "1240.00", "销售方": "海港印刷有限公司"}'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默访问日志
        pass

    def _send(self, payload: dict, code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._send({"data": [{"id": "xiaomi-ocr-0", "object": "model"}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        content = payload.get("messages", [{}])[0].get("content", [])
        prompt = content[1]["text"] if len(content) > 1 else ""
        max_tokens = payload.get("max_tokens", 4096)

        if "JSON" in prompt:
            text = KIE
        elif "single word" in prompt:
            text = "42 万元"
        elif "OTSL" in prompt:
            text = DOC
        else:
            text = DOC

        truncated = len(text) > max_tokens * 4
        self._send({
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "model": payload.get("model", "xiaomi-ocr-0"),
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "length" if truncated else "stop",
            }],
            "usage": {"prompt_tokens": 1500, "completion_tokens": len(text), "total_tokens": 1500 + len(text)},
        })


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18111), Handler).serve_forever()
