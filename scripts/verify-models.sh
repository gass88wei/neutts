#!/usr/bin/env bash
# 按上游仓库（neuphonic/neutts-mini-1）的已知 sha256 校验
# 三个模型权重与日语词典（japanese/）；哈希取自仓库内 SHA256SUMS
set -euo pipefail
DIR="${1:?usage: verify-models.sh <models-dir>}"
cd "$DIR"

check() {
  local name="$1" want="$2"
  test -s "$name" || { echo "missing or empty: $name"; return 1; }
  echo "${want}  ${name}" | sha256sum -c -
}

# 模型权重
check neutts-backbone-q8_0.gguf 03385d49ed39ff33cb560cb996b4d687c2bd504d9f9cc4bc1e829ee6deb7c119
check neutts-decoder-q8_0.gguf 3d08dd4dc9ba827b15aa14dc6e3f84bf5fee78d72f4e70ceb204090025bdc72d
check neutts-voice-encoder-q8_0.gguf 716fae94ff76eabd4dca162e6b07f37f4c8b020478bf67ee84dc0b7f9a7a4f08

# 日语词典（ja 必需）
check japanese/sys.dic ca57d9029691a70a5dfb99afc2844180256161d7130da65b1a867510e129b9a6
check japanese/char.bin 888ee94c5a8a7a26d24ab3f1b7155441351954fd51ea06b4a2f78bd742492b2f
check japanese/matrix.bin 62fd16b4f64c851d5dc352ef0d5740c5fc83ddc7c203b2b0b1fc5271969a14ce
check japanese/unk.dic ce97851ecda075914fa3ffe7294a1ab34ee4f6d56ba6bf9197d74143b5dffbfe
check japanese/left-id.def db1adac8a7f9e5854cd82ea044c85115249206c8181b9d88cf92ae2ee5e87b84
check japanese/right-id.def db1adac8a7f9e5854cd82ea044c85115249206c8181b9d88cf92ae2ee5e87b84
check japanese/pos-id.def 3460aa742053085af47cdfc889a1e0e6f557e89b406e501ba81c9ccc286de0c7
check japanese/rewrite.def 7f7c8dfbfe24092e8a149a9b6e0a3a7f1c2cf37d6c3dc29d1cccc6c004da9c1c
check japanese/COPYING f4eca42ebd930e2c6e57fca58319d989bebcd1510cb7714b149c50f5425135ea

echo "OK: model weights and Japanese dictionary match pinned sha256"
