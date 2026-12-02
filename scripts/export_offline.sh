#!/usr/bin/env bash
# 在联网机器上打包可离线交付的安装包：
#   xiaomi-ocr-offline-<TAG>.tar.gz
#   内含：镜像 tar、GGUF 模型、compose、安装脚本、文档、校验和
# 用法：scripts/export_offline.sh [--no-models]
#   镜像不含模型权重，默认必须随包附带 GGUF；
#   --no-models：目标机器已有 GGUF 时可不随包分发（再由 MODELS_DIR 指向已有目录）
# GPU 离线包：TAG=1.0.0-cuda COMPOSE_FILE=docker-compose.gpu.yml scripts/export_offline.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${TAG:-1.0.0}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
SKIP_MODELS=0
for arg in "$@"; do
    case "${arg}" in
        --no-models) SKIP_MODELS=1 ;;
        *) echo "未知参数：${arg}" >&2; exit 2 ;;
    esac
done

IMAGE="xiaomi-ocr:${TAG}"
OUT="${ROOT}/dist/xiaomi-ocr-offline-${TAG}"
cd "${ROOT}"

if ! docker image inspect "${IMAGE}" > /dev/null 2>&1; then
    echo "本地没有 ${IMAGE}，先执行 scripts/build.sh" >&2
    exit 1
fi

rm -rf "${OUT}"
mkdir -p "${OUT}/docs"

echo "导出镜像 ${IMAGE}（压缩中，几分钟）"
docker save "${IMAGE}" | gzip -9 > "${OUT}/image.tar.gz"

if [ ! -f "${COMPOSE_FILE}" ]; then
    echo "找不到 ${COMPOSE_FILE}" >&2
    exit 1
fi
cp "${COMPOSE_FILE}" "${OUT}/docker-compose.yml"
cp .env.example "${OUT}/env.example"
cp docs/*.md "${OUT}/docs/" 2>/dev/null || true

# 镜像不含模型权重：离线包必须附带 GGUF，运行时由 compose 挂载到 /models
if [ "${SKIP_MODELS}" != "1" ]; then
    main_model="$(find models -maxdepth 1 -name '*.gguf' ! -name '*mmproj*' 2>/dev/null | head -n1 || true)"
    if [ -z "${main_model}" ]; then
        echo "错误：models/ 中没有主模型 GGUF（非 mmproj），请先运行 scripts/fetch_models.sh" >&2
        echo "（目标机器已有权重时可加 --no-models，并在 .env 用 MODELS_DIR 指向已有目录）" >&2
        exit 1
    fi
    if [ -z "$(find models -maxdepth 1 -name '*mmproj*.gguf' 2>/dev/null | head -n1 || true)" ]; then
        echo "警告：models/ 中未找到 mmproj 视觉投影器，图片输入将不可用。" >&2
    fi
    echo "附带 GGUF 权重（运行时挂载进容器 /models，换档只需替换文件后重启）"
    mkdir -p "${OUT}/models"
    cp models/*.gguf "${OUT}/models/"
fi

cat > "${OUT}/install.sh" <<'INSTALL'
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "== 1/5 环境检查 =="
command -v docker > /dev/null || { echo "未安装 docker，请先安装 Docker Engine 20.10+"; exit 1; }
docker compose version > /dev/null 2>&1 || { echo "缺少 docker compose 插件（docker compose v2）"; exit 1; }

echo "== 2/5 校验安装包完整性 =="
sha256sum -c SHA256SUMS

echo "== 3/5 导入镜像 =="
docker load -i image.tar.gz

if [ ! -f .env ]; then
    cp env.example .env
    echo "已生成 .env，可按需修改端口与并发（默认 8787）"
fi

echo "== 4/5 检查模型文件 =="
MODELS_DIR="$(sed -n 's/^MODELS_DIR=//p' .env | tail -n1)"
MODELS_DIR="${MODELS_DIR:-./models}"
main_model="$(find "${MODELS_DIR}" -maxdepth 1 -name '*.gguf' ! -name '*mmproj*' 2>/dev/null | head -n1 || true)"
if [ -z "${main_model}" ]; then
    echo "模型目录 ${MODELS_DIR} 中没有主模型 GGUF（非 mmproj）。" >&2
    echo "请把 Xiaomi-OCR-0 的 GGUF（主模型 + mmproj）放进去，" >&2
    echo "或修改 .env 的 MODELS_DIR 指向已有权重目录，再重新执行本脚本。" >&2
    exit 1
fi
if [ -z "$(find "${MODELS_DIR}" -maxdepth 1 -name '*mmproj*.gguf' 2>/dev/null | head -n1 || true)" ]; then
    echo "警告：${MODELS_DIR} 中未找到 mmproj 视觉投影器，图片输入将不可用。" >&2
fi
echo "模型文件："
ls -lh "${MODELS_DIR}"/*.gguf

echo "== 5/5 启动服务 =="
TAG_VAL="$(sed -n 's/^TAG=//p' .env | tail -n1)"
TAG_VAL="${TAG_VAL:-1.0.0}"
if ! docker image inspect "xiaomi-ocr:${TAG_VAL}" > /dev/null 2>&1; then
    echo "镜像 xiaomi-ocr:${TAG_VAL} 不存在：请确认 .env 的 TAG 与导入的镜像一致（或重新执行 docker load）。" >&2
    exit 1
fi
docker compose --env-file .env up -d
sleep 5
docker compose ps

HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "服务已启动："
echo "  GUI      http://${HOST_IP:-<本机IP>}:8787/"
echo "  MCP      http://${HOST_IP:-<本机IP>}:8787/mcp"
echo "  REST     http://${HOST_IP:-<本机IP>}:8787/api/ocr"
echo
echo "首次启动模型加载约 1–3 分钟，用下面命令确认："
echo "  docker logs -f xiaomi-ocr"
INSTALL
chmod +x "${OUT}/install.sh"

# GPU 包的 .env 预设与 CPU 包不同（资源与并发按 4090 预调）
if [[ "${COMPOSE_FILE}" == *gpu* ]]; then
    ENV_CPUS=8; ENV_MEMORY=16g; ENV_SLOTS=4
else
    ENV_CPUS=4; ENV_MEMORY=6g; ENV_SLOTS=2
fi

cat > "${OUT}/.env" <<ENVEOF
MODELS_DIR=./models
TAG=${TAG}
PORT=8787
CPUS=${ENV_CPUS}
MEMORY=${ENV_MEMORY}
OCR_SLOTS=${ENV_SLOTS}
OCR_CONCURRENCY=${ENV_SLOTS}
OCR_JOB_WORKERS=${ENV_SLOTS}
ENVEOF

# .env 是用户可编辑的配置，不参与校验和（否则改配置后无法重跑 install.sh）
(
    cd "${OUT}"
    find . -type f ! -name SHA256SUMS ! -name .env -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)

ARCHIVE="${ROOT}/dist/xiaomi-ocr-offline-${TAG}.tar.gz"
tar -C "${ROOT}/dist" -czf "${ARCHIVE}" "xiaomi-ocr-offline-${TAG}"

echo
echo "完成：${ARCHIVE}"
ls -lh "${ARCHIVE}"
echo "拷贝到内网后：tar -xzf $(basename "${ARCHIVE}") && cd xiaomi-ocr-offline-${TAG} && ./install.sh"
