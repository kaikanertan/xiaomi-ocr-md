# syntax=docker/dockerfile:1.6
ARG LLAMA_CPP_REF=d89651a7b205c03c4a0b13cd0646d400dc929f79

# ------------------------------------------------------------------ 构建 llama.cpp
FROM debian:bookworm-slim AS llama-builder
ARG LLAMA_CPP_REF
ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        git ca-certificates build-essential cmake \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src/llama.cpp
RUN git clone --filter=blob:none https://github.com/ggml-org/llama.cpp.git . \
    && git checkout "${LLAMA_CPP_REF}"

# GGML_NATIVE=OFF：产物可迁移，避免在老 CPU 上因 AVX512 指令非法退出
RUN cmake -B build -DCMAKE_BUILD_TYPE=Release \
        -DGGML_NATIVE=OFF \
        -DLLAMA_CURL=OFF \
        -DLLAMA_BUILD_TESTS=OFF \
        -DLLAMA_BUILD_EXAMPLES=OFF \
        -DLLAMA_BUILD_SERVER=ON \
        -DBUILD_SHARED_LIBS=ON \
    && cmake --build build --config Release -j"$(nproc)" --target llama-server

RUN mkdir -p /out/bin /out/lib \
    && cp build/bin/llama-server /out/bin/ \
    && (cp -P build/bin/*.so* /out/lib/ 2>/dev/null || true)

# ------------------------------------------------------------------ 运行镜像
FROM python:3.11-slim-bookworm
ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 libstdc++6 ca-certificates curl tini \
    && rm -rf /var/lib/apt/lists/*

COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /app
COPY app /app/app
COPY vendor /app/vendor
COPY THIRD_PARTY_NOTICES.md /app/THIRD_PARTY_NOTICES.md
COPY docker/entrypoint.sh /usr/local/bin/entrypoint
RUN chmod +x /usr/local/bin/entrypoint

COPY --from=llama-builder /out/bin/llama-server /opt/llama/bin/llama-server
COPY --from=llama-builder /out/lib/ /opt/llama/lib/

# 模型不打包进镜像：部署时通过 volumes 将宿主机 models 目录挂到 /models，
# 换量化档 / 换模型只需替换宿主机文件后重启，无需重建镜像。

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LD_LIBRARY_PATH=/opt/llama/lib \
    OCR_MODEL_DIR=/models \
    OCR_DATA_DIR=/data \
    OCR_BACKEND_URL=http://127.0.0.1:8080/v1 \
    OCR_MODEL_NAME=xiaomi-ocr-0 \
    OCR_MAX_IMAGE_EDGE=2048 \
    OCR_CONCURRENCY=2 \
    OCR_JOB_WORKERS=2

VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=10s --start-period=150s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8787/api/health > /dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint"]
