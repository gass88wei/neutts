#!/usr/bin/env bash
# 按 Hugging Face 仓库自带的 SHA256SUMS 校验三个模型权重文件
set -euo pipefail
DIR="${1:?usage: verify-models.sh <models-dir>}"
cd "$DIR"
test -s SHA256SUMS
TMP=$(mktemp)
trap 'rm -f "$TMP"' EXIT
grep -E '(neutts-backbone-q8_0\.gguf|neutts-decoder-q8_0\.gguf|neutts-voice-encoder-q8_0\.gguf)$' SHA256SUMS > "$TMP"
test "$(wc -l < "$TMP")" -eq 3 || { echo "ERROR: SHA256SUMS 中未找到 3 个模型权重条目" >&2; cat SHA256SUMS >&2; exit 1; }
sha256sum -c "$TMP"
echo "OK: model weights match SHA256SUMS"
