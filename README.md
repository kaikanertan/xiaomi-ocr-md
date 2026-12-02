# Xiaomi-OCR-0 离线文档智能服务

面向**内网离线、纯 CPU、无鉴权**场景的一体化部署包：把小米开源的 0.8B 文档解析模型封装成
「浏览器界面 + REST 接口 + MCP 服务」三合一的单容器服务，模型权重随安装包分发、运行时挂载进容器，交付后不需要任何外网。

- 输入：JPG / PNG / WEBP / TIFF / PDF（多页）
- 输出：Markdown（表格自动转 HTML、公式保留 LaTeX）、字段抽取 JSON、文档问答
- 入口：`http://<host>:8787`（GUI）、`/api/ocr`（REST）、`/mcp`（MCP Streamable HTTP）

## 一、架构

```
┌─────────────── 单个容器 xiaomi-ocr ───────────────┐
│  FastAPI (8787)                                  │
│   ├── /            浏览器界面（拖拽、预览、历史）  │
│   ├── /api/ocr     同步识别（multipart）          │
│   ├── /api/v1/ocr  同步识别（JSON + base64）      │
│   ├── /api/tasks   异步批量任务 + 轮询进度        │
│   └── /mcp         MCP 工具（Agent 直接调用）     │
│          │                                        │
│   llama.cpp llama-server (127.0.0.1:8080)         │
│          └── GGUF 权重 + mmproj 视觉投影器        │
│                        └── /models（宿主机挂载）  │
│   SQLite 历史与结果 ── /data（命名卷持久化）      │
└───────────────────────────────────────────────────┘
```

容器内只暴露 8787 一个端口；推理进程绑定在本机回环地址，不对外。

## 二、前置条件

| 项 | 要求 |
|---|---|
| Docker | 20.10+，含 `docker compose` v2 插件 |
| 机器 | 建议 4 核 8G 起；纯 CPU 推理，不需要 GPU |
| 磁盘 | 镜像约 0.6–0.8 GB，另加模型 GGUF 约 1.1 GB（独立分发），数据卷按业务量增长 |
| 网络 | 构建与下载模型时需要外网；**部署运行阶段完全离线** |

## 三、部署路径

### 路径 A：联网机器先构建，再导出离线包

```bash
# 1) 从 ModelScope 下载 GGUF 权重（Q6_K 主模型约 0.6GB + mmproj 约 0.2GB）
scripts/fetch_models.sh                 # 可加 QUANT=Q4_K_M 换更小档；默认 Q6_K

# 2) 构建镜像（首次会编译 llama.cpp，约 10–20 分钟；镜像不含模型权重）
scripts/build.sh

# 3) 打包离线交付物（镜像 tar + GGUF 模型 + 安装脚本）
scripts/export_offline.sh                # 生成 dist/xiaomi-ocr-offline-1.0.0.tar.gz
```

模型不打进镜像：离线包内的 GGUF 以独立目录随包分发，部署时由 compose 把
`MODELS_DIR`（默认 `./models`）挂载进容器 `/models`，换模型 / 换量化档只需替换文件重启，无需重建镜像。

拷贝到内网机器后：

```bash
tar -xzf xiaomi-ocr-offline-1.0.0.tar.gz
cd xiaomi-ocr-offline-1.0.0
./install.sh          # 校验 → docker load → docker compose up -d
```

### 路径 B：本机直接 compose 启动（也需要一次外网构建）

```bash
scripts/fetch_models.sh                 # 从 ModelScope 拉权重到 ./models，运行时挂载
cp .env.example .env
docker compose up -d --build
docker compose logs -f
```

首次启动会先加载模型，`/api/health` 返回 `ready: true` 后才可用（约 1–3 分钟，取决于 CPU 与磁盘）。

### 路径 C：GPU 版（RTX 4090 24G，可选）

CPU 版镜像不含 GPU；有 4090 的机器用专用 Dockerfile 构建 `*-cuda` 变体，llama.cpp 走 CUDA 后端：

```bash
# 1) 权重：24G 显存建议直接 BF16（最高保真，约 1.5G）
QUANT=BF16 scripts/fetch_models.sh

# 2) 构建镜像（约 15–30 分钟；编译限额见 build.sh 的 BUILD_CPUS）
TAG=1.0.0-cuda DOCKERFILE=docker/Dockerfile.cuda scripts/build.sh

cp .env.gpu.example .env              # GPU 专用模板：TAG/资源/并发已按 4090 预调
docker compose -f docker-compose.gpu.yml --env-file .env up -d
docker compose -f docker-compose.gpu.yml logs -f
```

**GPU 机器前置**：
- NVIDIA 驱动 ≥ 580（镜像内为 CUDA 13.0；老驱动机器构建时加 `CUDA_VERSION=12.4.1`，需驱动 ≥ 550）
- `nvidia-container-toolkit`，并执行
  `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`
- 宿主机 `nvidia-smi` 能看到卡

**要点**：
- `CUDA_ARCH` 默认 89（Ada/4090）；其它卡如 2080 Ti 用 `CUDA_ARCH=75`
- compose 已带 `-ngl 99 -fa on`：全部层 + 视觉投影卸载到显存，FlashAttention 开启
- 显存预算：BF16 主模型 1.5G + mmproj 0.2G + KV/缓冲 ≈ 4G（16k 上下文），24G 卡余量充足；
  可把 `OCR_CONTEXT` 提到 32768、`OCR_SLOTS` 提到 4–8
- `build.sh` 默认开 AVX512/AMX（编译期开关，要求目标 CPU 支持，加速 CPU 侧少量算子）；
  目标 CPU 较老时构建加 `AVX512=OFF AMX=OFF`
- 离线 GPU 交付包：`TAG=1.0.0-cuda COMPOSE_FILE=docker-compose.gpu.yml scripts/export_offline.sh`

## 四、使用

### 4.1 浏览器界面

打开 `http://<host>:8787`：

1. 拖入图片或 PDF（可多选，单文件默认上限 80MB）
2. 选择任务：**文档解析 / 字段抽取 / 文档问答**
3. 「开始解析」后左侧显示进度，右侧实时出结果，可复制或下载 `.md` / `.json`
4. 下方有最近 15 条历史记录，点击即可重新打开结果

### 4.2 REST

```bash
# 单文件，直接返回内容
curl -F "file=@合同.pdf" -F "task=document" http://<host>:8787/api/ocr

# JSON + base64（Agent、脚本更友好）
curl -X POST http://<host>:8787/api/v1/ocr -H "Content-Type: application/json" \
  -d '{"image_base64":"...","task":"kie","fields":["发票号码","金额"]}'

# 异步批量：提交后轮询
curl -F "files=@a.png" -F "files=@b.pdf" http://<host>:8787/api/tasks
curl http://<host>:8787/api/tasks/<id>
```

### 4.3 MCP（Agent）

服务端点：`http://<host>:8787/mcp`，工具：`ocr_image`、`ocr_pdf`、`kie_image`、`vqa_image`、`service_status`。
详见 [docs/AGENT.md](docs/AGENT.md)。

```bash
claude mcp add xiaomi-ocr --transport http http://<host>:8787/mcp
```

## 五、配置项

改 `.env` 后 `docker compose up -d` 生效（`docker compose restart` 不会重读环境变量时用 up）。

| 变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | 8787 | 宿主机端口 |
| `MODELS_DIR` | ./models | 宿主机模型目录，只读挂载到容器 `/models` |
| `CPUS` / `MEMORY` | 4 / 6g | 容器资源上限 |
| `OCR_SLOTS` | 2 | llama.cpp 并行槽位数（`-np`） |
| `OCR_CONCURRENCY` | 2 | 进程内同时推理上限，建议与 `OCR_SLOTS` 相等 |
| `OCR_JOB_WORKERS` | 2 | 异步任务线程数 |
| `OCR_CONTEXT` | 16384 | 上下文长度；`OCR_SLOTS * 单页 tokens` 不能超过它 |
| `OCR_MAX_IMAGE_EDGE` | 2048 | 图片长边缩放上限，降它提速、升它提精度 |
| `OCR_MAX_TOKENS` | 4096 | 单页/单区域默认输出上限 |
| `OCR_MAX_TOKENS_LIMIT` | 8192 | 自动扩预算时的硬上限 |
| `OCR_PDF_DPI` | 150 | PDF 渲染分辨率，小字密集可到 200 |
| `OCR_PDF_MAX_PAGES` | 50 | 单文件最多处理页数 |
| `OCR_MAX_UPLOAD_MB` | 80 | 单文件大小上限 |
| `OCR_QUEUE_LIMIT` | 20 | 队列积压上限，超出返回 429 |
| `OCR_GGUF` / `OCR_MMPROJ` | 自动发现 | 指定模型文件路径（换量化档时用） |

## 六、性能预期（纯 CPU）

单页 A4、默认 `max_edge=2048`：

| 机器 | 单页耗时（约） | 日处理量（串行 8 小时） |
|---|---|---|
| 4 核 | 40–70 秒 | 400–600 页 |
| 8 核 | 20–40 秒 | 800–1200 页 |
| 16 核 | 12–25 秒 | 1500+ 页 |

小团队「并发≤5、日百页」的预期下余量充足。想更快：降 `OCR_MAX_IMAGE_EDGE` 到 1536、用 Q6_K/Q4_K_M 量化、提高 `OCR_SLOTS` 并同步提高 `OCR_CONTEXT`。详见 [docs/OPS.md](docs/OPS.md)。

## 七、数据与备份

- 结果与历史在命名卷 `ocr-data`（容器内 `/data/jobs.db`），删容器不丢
- 备份：`docker run --rm -v xiaomi-ocr_ocr-data:/data -v $PWD:/out alpine tar czf /out/backup.tgz -C /data .`
- 保留条数由 `OCR_KEEP_JOBS`（默认 200）控制，超出自动清理最旧记录

## 八、已知限制

- **区域模式未包含**：官方 `region` 模式依赖 PaddlePaddle + PP-DocLayoutV3，体积与 CPU 开销大，本包只做整页模式。整页模式对手写、书法、古籍、非常规版式反而更稳。
- **KIE / VQA 只支持单页图片**：PDF 请用文档解析后自行检索；需要结构化抽取时逐页转图再调 `kie_image`。
- **量化不是官方权重**：默认 Q6_K 的 GGUF 来自社区转换（见 `THIRD_PARTY_NOTICES.md`），官方 benchmark 分数只对原 BF16 权重成立。
- **无鉴权**：按「纯内网使用」设计，务必只在内网暴露 8787，或前置反向代理做认证。
- **长页面可能截断**：输出上限 4096 tokens，超高密度页面会提示截断，按提示调 `OCR_MAX_TOKENS` 或拆分页面。

## 九、目录结构

```
.
├── app/                 服务端：FastAPI、推理层、任务队列、MCP、前端静态页
├── vendor/xiaomi_ocr/   官方 Apache-2.0 后处理（OTSL→HTML、公式分隔符、重复截断清理）
├── docker/              Dockerfile、入口脚本、Python 依赖
├── models/              GGUF 权重目录（构建不打包，运行时挂载，不随代码提交）
├── scripts/             下载模型、构建、离线打包
├── docs/                Agent 接入说明、运维手册
├── docker-compose.yml
└── tests/               假后端 + 接口/后处理测试
```

## 十、许可

模型权重 Apache-2.0（Xiaomi / SeerRay-Lab）。本工程代码自行编写；`vendor/` 下的后处理逻辑来自官方仓库，
已保留出处与许可说明，见 `THIRD_PARTY_NOTICES.md`。
