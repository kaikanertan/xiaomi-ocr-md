#!/usr/bin/env bash
# 在可以联网的机器上执行：从 ModelScope 下载 GGUF 权重与视觉投影器到 models/
set -euo pipefail

# 上游仓库只提供 BF16 / Q3_K_L / Q3_K_M / Q4_K_M / Q4_K_S / Q5_K_M / Q5_K_S / Q6_K，
# 没有 Q8_0，默认用 Q6_K（体积与质量折中）。
QUANT="${QUANT:-Q6_K}"
REPO="${REPO:-prithivMLmods/Xiaomi-OCR-0-GGUF}"
ENDPOINT="${MS_ENDPOINT:-https://modelscope.cn}"
REVISION="${REVISION:-master}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${DEST:-${ROOT}/models}"

MODEL_URL="${ENDPOINT}/models/${REPO}/resolve/${REVISION}/Xiaomi-OCR-0.${QUANT}.gguf"
MMPROJ_URL="${ENDPOINT}/models/${REPO}/resolve/${REVISION}/Xiaomi-OCR-0.mmproj-bf16.gguf"

mkdir -p "${DEST}"

for url in "${MODEL_URL}" "${MMPROJ_URL}"; do
    name="$(basename "${url%%\?*}")"
    if [ -f "${DEST}/${name}" ]; then
        echo "已存在，跳过：${name}"
        continue
    fi
    echo "下载 ${name}"
    if ! curl -fL --retry 3 --retry-delay 5 --connect-timeout 20 -o "${DEST}/${name}.part" "${url}"; then
        rm -f "${DEST}/${name}.part"
        echo "下载失败：${url}" >&2
        echo "请确认 QUANT=${QUANT} 在上游仓库中存在（见 https://modelscope.cn/models/${REPO}/files）" >&2
        exit 1
    fi
    mv "${DEST}/${name}.part" "${DEST}/${name}"
done

echo
echo "文件清单（请核对体积，Q6_K 主模型约 0.6GB、BF16 约 1.5GB、mmproj 约 0.2GB）："
ls -lh "${DEST}"
echo
echo "SHA256（可写进交付记录）："
sha256sum "${DEST}"/*.gguf
