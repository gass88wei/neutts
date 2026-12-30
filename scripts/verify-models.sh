#!/usr/bin/env bash
# 按固定 revision（neuphonic/neutts-mini-1 @ 0d00c58515ae2063ef41a9781a64005a0bab6ed0）
# 的已知 sha256 校验三个模型权重文件，与 neuttsjs models.json 中的清单一致
set -euo pipefail
DIR="${1:?usage: verify-models.sh <models-dir>}"
cd "$DIR"
declare -A WANT=(
  [neutts-backbone-q8_0.gguf]=03385d49ed39ff33cb560cb996b4d687c2bd504d9f9cc4bc1e829ee6deb7c119
  [neutts-decoder-q8_0.gguf]=3d08dd4dc9ba827b15aa14dc6e3f84bf5fee78d72f4e70ceb204090025bdc72d
  [neutts-voice-encoder-q8_0.gguf]=716fae94ff76eabd4dca162e6b07f37f4c8b020478bf67ee84dc0b7f9a7a4f08
)
for name in neutts-backbone-q8_0.gguf neutts-decoder-q8_0.gguf neutts-voice-encoder-q8_0.gguf; do
  test -s "$name"
  echo "${WANT[$name]}  $name" | sha256sum -c -
done
echo "OK: model weights match pinned sha256"
