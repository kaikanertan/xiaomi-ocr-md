#!/usr/bin/env bash
# 容器入口：先拉起本机 llama.cpp 推理服务，就绪后再启动 Web 服务。
set -euo pipefail

DATA_DIR="${OCR_DATA_DIR:-/data}"
LOG="${DATA_DIR}/logs/llama-server.log"
mkdir -p "${DATA_DIR}/logs"

log() { echo "[entrypoint] $*"; }

# OCR_LOCAL_BACKEND=0 时不再自己拉起 llama.cpp，直接连外部 OpenAI 兼容后端
if [ "${OCR_LOCAL_BACKEND:-1}" = "1" ]; then
    MODEL="${OCR_GGUF:-}"
    if [ -z "${MODEL}" ]; then
        MODEL="$(find /models -maxdepth 1 -name '*.gguf' ! -name '*mmproj*' 2>/dev/null | sort | head -n1 || true)"
    fi
    MMPROJ="${OCR_MMPROJ:-}"
    if [ -z "${MMPROJ}" ]; then
        MMPROJ="$(find /models -maxdepth 1 -name '*mmproj*.gguf' 2>/dev/null | head -n1 || true)"
    fi

    if [ -z "${MODEL}" ] || [ ! -f "${MODEL}" ]; then
        log "错误：/models 下没有 GGUF 模型文件。"
        log "请确认宿主机 models 目录已挂载（compose 变量 MODELS_DIR）且含有 GGUF，或设置 OCR_GGUF。"
        exit 1
    fi
    if [ -z "${MMPROJ}" ] || [ ! -f "${MMPROJ}" ]; then
        log "警告：未找到 mmproj 视觉投影器，图片输入将不可用。"
        MMPROJ=""
    fi

    if [ -z "${OCR_LLAMA_EXTRA_ARGS+x}" ]; then
        OCR_LLAMA_EXTRA_ARGS="--jinja -ngl 0"
    fi

    LLAMA_ARGS=(
        -m "${MODEL}"
        --host 127.0.0.1
        --port 8080
        -c "${OCR_CONTEXT:-16384}"
        -t "${OCR_THREADS:-$(nproc)}"
        -np "${OCR_SLOTS:-2}"
    )
    if [ -n "${MMPROJ}" ]; then
        LLAMA_ARGS+=(--mmproj "${MMPROJ}")
    fi

    log "启动 llama-server：${MODEL}"
    # word-splitting 是有意为之：让 OCR_LLAMA_EXTRA_ARGS 可以写多个参数
    # shellcheck disable=SC2086
    /opt/llama/bin/llama-server "${LLAMA_ARGS[@]}" ${OCR_LLAMA_EXTRA_ARGS} >> "${LOG}" 2>&1 &
    LLAMA_PID=$!
    trap 'kill ${LLAMA_PID} 2>/dev/null || true' TERM INT

    WAIT="${OCR_BACKEND_READY_TIMEOUT:-240}"
    ready=0
    for _ in $(seq 1 "${WAIT}"); do
        if curl -fsS http://127.0.0.1:8080/v1/models > /dev/null 2>&1; then
            ready=1
            break
        fi
        if ! kill -0 "${LLAMA_PID}" 2>/dev/null; then
            log "llama-server 提前退出，日志尾部："
            tail -n 30 "${LOG}" || true
            exit 1
        fi
        sleep 1
    done
    if [ "${ready}" != "1" ]; then
        log "推理服务在 ${WAIT}s 内未就绪，日志尾部："
        tail -n 30 "${LOG}" || true
        exit 1
    fi
    log "模型已就绪（耗时约 ${WAIT}s 内），启动 Web 服务"
fi

exec uvicorn app.main:app \
    --host 0.0.0.0 --port 8787 \
    --workers 1 \
    --timeout-keep-alive 120
