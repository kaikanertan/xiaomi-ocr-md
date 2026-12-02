#!/usr/bin/env bash
# 构建镜像（需要外网，仅构建阶段使用）
# CPU 版：scripts/build.sh
# GPU 版：TAG=1.0.0-cuda DOCKERFILE=docker/Dockerfile.cuda scripts/build.sh
#         CUDA_ARCH 默认 89（RTX 4090）；其它卡如 2080 Ti 用 CUDA_ARCH=75
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${TAG:-1.0.0}"
DOCKERFILE="${DOCKERFILE:-docker/Dockerfile}"
LLAMA_CPP_REF="${LLAMA_CPP_REF:-d89651a7b205c03c4a0b13cd0646d400dc929f79}"
CUDA_ARCH="${CUDA_ARCH:-89}"
CUDA_VERSION="${CUDA_VERSION:-13.0.0}"
AVX512="${AVX512:-ON}"
AMX="${AMX:-ON}"
# 编译限额：docker build 层面的 cgroup 硬顶，默认只用一半核（至少 2），
# 避免 nvcc 把整机卡死；机器忙时可 BUILD_CPUS=4 再调低
AVAIL_CPUS="$(nproc)"
BUILD_CPUS="${BUILD_CPUS:-$((AVAIL_CPUS / 2 < 2 ? 2 : AVAIL_CPUS / 2))}"

cd "${ROOT}"

echo "构建 xiaomi-ocr:${TAG}（${DOCKERFILE}，llama.cpp ${LLAMA_CPP_REF}，编译限额 ${BUILD_CPUS} 核）"
docker build \
    -f "${DOCKERFILE}" \
    --cpu-quota $((BUILD_CPUS * 100000)) --cpu-period 100000 \
    --build-arg LLAMA_CPP_REF="${LLAMA_CPP_REF}" \
    --build-arg CUDA_ARCH="${CUDA_ARCH}" \
    --build-arg CUDA_VERSION="${CUDA_VERSION}" \
    --build-arg AVX512="${AVX512}" \
    --build-arg AMX="${AMX}" \
    -t "xiaomi-ocr:${TAG}" \
    .

echo "完成。镜像大小（不含模型，运行时挂载）："
docker images --filter "reference=xiaomi-ocr:${TAG}" --format "{{.Repository}}:{{.Tag}} {{.Size}}"
