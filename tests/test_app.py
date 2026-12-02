"""端到端接口测试：用假后端替代模型，验证上传→解析→下载→MCP 全链路。"""

from __future__ import annotations

import io
import os
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("OCR_DATA_DIR", "/tmp/ocr-test-data")
os.environ.setdefault("OCR_BACKEND_URL", "http://127.0.0.1:18111/v1")
os.environ.setdefault("OCR_MAX_TOKENS", "512")

from PIL import Image  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from tests.fake_backend import Handler  # noqa: E402

from http.server import ThreadingHTTPServer  # noqa: E402

import anyio  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def fake_backend():
    server = ThreadingHTTPServer(("127.0.0.1", 18111), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.5)
    yield
    server.shutdown()


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as instance:
        yield instance


def _png() -> bytes:
    image = Image.new("RGB", (900, 1200), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf() -> bytes:
    page = Image.new("RGB", (900, 1200), "white")
    buffer = io.BytesIO()
    page.save(buffer, format="PDF", save_all=True, append_images=[page])
    return buffer.getvalue()


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ready"] is True


def test_document_markdown_converts_otsl(client):
    response = client.post(
        "/api/ocr",
        files={"file": ("page.png", _png(), "image/png")},
        data={"task": "document"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "markdown"
    assert "<table>" in body["content"]
    assert "<fcel>" not in body["content"]


def test_sync_ocr_does_not_block_other_requests(monkeypatch):
    """同步 multipart 推理不得卡住同一事件循环上的其他请求。"""
    import asyncio
    import httpx

    transport = httpx.ASGITransport(app=app)
    inference_started = threading.Event()
    allow_inference_to_finish = threading.Event()
    response_holder = []

    def blocking_run(raw, **kwargs):
        inference_started.set()
        allow_inference_to_finish.wait()
        from app.engine import OcrResult

        return OcrResult(kind="markdown", content="ok", filename="page.png")

    async def exercise():
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            ocr_task = asyncio.create_task(http.post(
                "/api/ocr",
                files={"file": ("page.png", _png(), "image/png")},
                data={"task": "document"},
            ))
            try:
                with anyio.fail_after(2):
                    while not inference_started.is_set():
                        await anyio.sleep(0.01)
                with anyio.fail_after(1):
                    info = await http.get("/api/info")
                assert info.status_code == 200
            finally:
                allow_inference_to_finish.set()
            response_holder.append(await ocr_task)
            assert response_holder[0].status_code == 200

    with monkeypatch.context() as patch:
        patch.setattr("app.main.get_engine", lambda: type("FakeEngine", (), {"run": staticmethod(blocking_run)})())
        anyio.run(exercise)


def test_kie_returns_json(client):
    response = client.post(
        "/api/ocr",
        files={"file": ("invoice.png", _png(), "image/png")},
        data={"task": "kie", "fields": "发票号码,金额"},
    )
    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "json"
    assert "INV-2048" in body["content"]


def test_json_base64_endpoint(client):
    import base64

    response = client.post("/api/v1/ocr", json={
        "image_base64": base64.b64encode(_png()).decode(),
        "task": "vqa",
        "question": "金额是多少？",
    })
    assert response.status_code == 200
    assert response.json()["content"].startswith("42")


def test_pdf_async_task_and_download(client):
    response = client.post(
        "/api/tasks",
        files={"files": ("book.pdf", _pdf(), "application/pdf")},
        data={"task": "document"},
    )
    assert response.status_code == 200
    job_id = response.json()["tasks"][0]["id"]

    deadline = time.time() + 30
    detail = {}
    while time.time() < deadline:
        detail = client.get(f"/api/tasks/{job_id}").json()
        if detail["status"] in {"done", "error"}:
            break
        time.sleep(0.5)

    assert detail["status"] == "done", detail.get("error")
    assert detail["pages"] == 2
    assert detail["progress"] == "2/2 页"

    download = client.get(f"/api/tasks/{job_id}/download?fmt=md")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]


def test_history_contains_jobs(client):
    rows = client.get("/api/history?limit=5").json()
    assert rows
    assert {"filename", "status", "chars"} <= set(rows[0])


def test_mcp_tools_available(client):
    init = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "pytest", "version": "0"}},
    }, headers={"Accept": "application/json, text/event-stream"})
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "xiaomi-ocr"

    listing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                          headers={"Accept": "application/json, text/event-stream"})
    names = {tool["name"] for tool in listing.json()["result"]["tools"]}
    assert {"ocr_image", "ocr_pdf", "kie_image", "vqa_image"} <= names
