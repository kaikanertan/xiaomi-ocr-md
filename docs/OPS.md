# 运维手册

## 一、常用命令

```bash
docker compose ps                       # 状态（healthy 才可用）
docker compose logs -f --tail=100       # Web 服务日志
docker logs -f xiaomi-ocr               # 同上
docker exec xiaomi-ocr tail -n 50 /data/logs/llama-server.log   # 推理引擎日志
docker compose restart                  # 重启（配置改动用 up -d）
docker compose down                     # 停止（保留数据卷）
docker stats xiaomi-ocr                 # CPU / 内存实时占用
```

健康检查：`curl http://127.0.0.1:8787/api/health` → `"ready": true` 即模型已加载。

## 二、启动期排障

| 现象 | 原因 | 处理 |
|---|---|---|
| 容器反复重启，日志有「没有 GGUF 模型」 | `MODELS_DIR` 目录为空或未挂载 | 确认 `.env` 的 `MODELS_DIR` 指向含 GGUF 的目录，或 `OCR_GGUF` 指向正确路径 |
| 日志出现 `error while handling argument "--jinja"` | 所用 llama.cpp 版本过旧 | 设 `OCR_LLAMA_EXTRA_ARGS="-ngl 0"`（去掉 `--jinja`） |
| 日志出现 `unknown model architecture` | llama.cpp 版本不认识 Qwen3.5-VL | 换用默认配的 `LLAMA_CPP_REF`，或升级 llama.cpp 后重建镜像 |
| 启动很慢 / 反复 `loading model` | 磁盘慢、模型在读 | 正常需 1–3 分钟；`start-period=150s` 已放宽 |
| 退出码 137 | 容器内存不足 | 提高 `MEMORY`，或降 `OCR_SLOTS`、`OCR_CONTEXT` |

`/api/health` 一直 503 但容器 healthy：模型进程在、接口未就绪 → 查 `llama-server.log` 尾部。

## 三、运行期排障

| 现象 | 原因 | 处理 |
|---|---|---|
| 单页超过 2 分钟 | CPU 弱 / 图太大 / 并发抢占 | 降 `OCR_MAX_IMAGE_EDGE=1536`、`OCR_PDF_DPI=120`，或提高 `OCR_SLOTS` |
| 结果被截断（`warnings` 里提示 tokens） | 页面过密 | 提高 `OCR_MAX_TOKENS`（≤ `OCR_MAX_TOKENS_LIMIT`），或按页拆分 |
| 表格变成一堆 `<fcel>` 文本 | 后处理未生效（极少见，通常在代码围栏里） | 检查内容是否被包在 ```` ``` ```` 中 |
| 公式显示成 `\[...\]` | 前端只是简单渲染 | 下载 `.md` 用 Typora/Obsidian/KaTeX 渲染 |
| 中文乱码 | 终端/客户端编码 | 响应均为 UTF-8，`curl` 加 `--compressed` 或换客户端 |
| 429 队列已满 | 提交过快 | 客户端加重试，或调 `OCR_QUEUE_LIMIT`、加实例 |
| 历史记录打不开 | 任务已被 `OCR_KEEP_JOBS` 清理 | 调大保留条数 |

## 四、性能调优

按优先级从高到低：

（GPU 机器另有专用路径：用 `docker/Dockerfile.cuda` 构建 + `docker-compose.gpu.yml` 启动，
推理降到秒级/页，量化档直接上 BF16，`OCR_SLOTS` 可放大到 4–8，详见 README「路径 C」。）

1. **线程数**：默认 `nproc`。若与其他服务共用机器，设 `OCR_THREADS=核数-2`。
2. **图片长边**：`OCR_MAX_IMAGE_EDGE` 2048 → 1536，耗时约降 40%，小字精度略降。发票/票据类可到 1280。
3. **量化档**：Q6_K（默认）→ Q5_K_M / Q4_K_M（更快、体积更小，公式/小字略差）→ BF16（最高保真，约 1.5 GB）。
   换档只需替换 `MODELS_DIR` 目录里的文件（或设 `OCR_GGUF`），然后 `docker compose up -d`，无需重建镜像。
4. **并行槽位**：`OCR_SLOTS` 提高能提升并发吞吐，但每个槽位分走上下文（`OCR_CONTEXT / OCR_SLOTS`），
   单页图像 token 较多时容易超限，建议 2–4，且与 `OCR_CONCURRENCY` 同步。
5. **PDF DPI**：150 是平衡点；表格细线、小字号才需要 200。

改完配置：

```bash
docker compose up -d      # 会重建容器并加载新环境变量
```

## 五、换后端 / 换模型

### 换成外部 vLLM（有 GPU 时）

```yaml
environment:
  OCR_LOCAL_BACKEND: "0"
  OCR_BACKEND_URL: "http://gpu-host:8000/v1"
  OCR_MODEL_NAME: "SeerRay-Lab/Xiaomi-OCR-0"
```

外部服务启动：

```bash
vllm serve SeerRay-Lab/Xiaomi-OCR-0 --host 0.0.0.0 --port 8000 --max-model-len 16384
```

### 换成 Ollama

```bash
ollama pull longwayxu/xiaomi-ocr-0:bf16
```

```yaml
environment:
  OCR_LOCAL_BACKEND: "0"
  OCR_BACKEND_URL: "http://ollama:11434/v1"
  OCR_MODEL_NAME: "longwayxu/xiaomi-ocr-0:bf16"
```

> 换成 vLLM 原版权重后，官方 benchmark 分数才有参照意义；GGUF 量化档的分数不可直接对比。

### 换成本地其他 GGUF

把新 GGUF 放进 `MODELS_DIR` 目录（或改 `MODELS_DIR` 指向新目录）后 `docker compose up -d`；
文件名不在自动发现规则内时（非 mmproj 的第一个 `.gguf` 按字典序）用 `OCR_GGUF` 显式指定：

```yaml
environment:
  OCR_GGUF: "/models/Xiaomi-OCR-0.Q6_K.gguf"
  OCR_MMPROJ: "/models/Xiaomi-OCR-0.mmproj-bf16.gguf"
```

## 六、备份、升级、回滚

```bash
# 备份数据卷（历史 + 结果）
docker run --rm -v xiaomi-ocr_ocr-data:/data -v "$PWD":/out alpine \
  tar czf /out/ocr-data-$(date +%F).tgz -C /data .

# 升级：新 tag 镜像导入后改 .env 的 TAG，再 up -d
docker load -i xiaomi-ocr-offline-1.1.0/image.tar.gz
sed -i 's/^TAG=.*/TAG=1.1.0/' .env
docker compose up -d

# 回滚：旧镜像仍在本地，改回 TAG 即可
```

数据库结构只增不改，回滚到旧版本镜像仍能读取旧库。

## 七、安全

本服务按「纯内网、无鉴权」设计，上线前请确认：

- 8787 只在内网网段可达（`iptables`/安全组不要映射到公网）
- 容器内推理端口 `8080` 绑定 `127.0.0.1`，不对外
- 如需账号保护，前置 nginx：

```nginx
location / {
    auth_basic "ocr";
    auth_basic_user_file /etc/nginx/.htpasswd;
    proxy_pass http://127.0.0.1:8787;
    proxy_read_timeout 600s;
    client_max_body_size 100m;
}
```

- 上传文件仅在内存中处理，落盘的是解析结果（`/data`），不含原始文件
- 日志中不记录文件内容，仅记录任务元信息

## 八、监控建议

| 指标 | 获取方式 |
|---|---|
| 就绪状态 | `GET /api/health`（503=未就绪） |
| 队列积压 | `/api/health` 的 `queue` 字段 |
| 资源占用 | `docker stats --no-stream xiaomi-ocr` |
| 单任务耗时 | `/api/history` 的 `elapsed_ms` |
| 失败率 | `/api/history` 中 `status=error` 占比 |

Prometheus 可直接抓取 `/api/health` 的 JSON，或用 `blackbox_exporter` 探活。

> （注：部分内容由豆包 AI 生成）