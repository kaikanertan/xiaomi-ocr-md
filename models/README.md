# 模型目录

模型权重**不打进镜像**：本目录在构建时被忽略，运行时由 compose 把它只读挂载进容器 `/models`。

需要放置的文件：

- `Xiaomi-OCR-0.Q6_K.gguf` —— 主模型，约 0.6 GB（默认档）
- `Xiaomi-OCR-0.mmproj-bf16.gguf` —— 视觉投影器，约 0.2 GB

获取方式：在能联网的机器上执行 `scripts/fetch_models.sh`，默认从 ModelScope 仓库
`prithivMLmods/Xiaomi-OCR-0-GGUF` 下载（可用 `QUANT=Q4_K_M` 换档；上游没有 Q8_0）。
GPU 版（Dockerfile.cuda）显存充裕，建议直接 `QUANT=BF16` 拿最高保真权重（约 1.5 GB）。

## 换模型 / 换量化档

替换本目录里的 GGUF 文件后 `docker compose up -d` 即可生效，**无需重建镜像**。
目录不在默认位置时，改 `.env` 的 `MODELS_DIR` 指向实际路径。

文件名不在自动发现规则内时（主模型取非 mmproj 的第一个 `.gguf`，投影器取 `*mmproj*.gguf`），
用环境变量 `OCR_GGUF` / `OCR_MMPROJ` 显式指定容器内路径。
