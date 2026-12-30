#!/usr/bin/env bash
# 校验 Go 二进制：
#   1) GLIBC 符号版本不高于 2.35（ubuntu-22.04 基线，覆盖用户本机 2.38）
#   2) 链接期不依赖 libwebkit2gtk（运行时由 webview.h dlopen 4.1/4.0）
#   3) 链接了 gtk3
set -euo pipefail
BIN="${1:?usage: verify-binary.sh <path-to-binary>}"
test -x "$BIN"

MAXSYM=$(readelf -V "$BIN" | grep -oE 'GLIBC_2\.[0-9]+' | sort -uV | tail -n 1 || true)
echo "max GLIBC symbol: ${MAXSYM:-none}"
if [ -n "$MAXSYM" ]; then
  VER="${MAXSYM#GLIBC_}"
  MAJOR="${VER%%.*}"
  MINOR="${VER##*.}"
  if [ "$MAJOR" -gt 2 ] || { [ "$MAJOR" -eq 2 ] && [ "$MINOR" -gt 35 ]; }; then
    echo "ERROR: $BIN requires GLIBC_${VER} (> 2.35 baseline)" >&2
    exit 1
  fi
fi

if readelf -d "$BIN" | grep -qi 'libwebkit2gtk'; then
  echo "ERROR: $BIN links libwebkit2gtk at link time (runtime dlopen is expected)" >&2
  exit 1
fi
if ! readelf -d "$BIN" | grep -qi 'libgtk-3'; then
  echo "ERROR: $BIN does not link libgtk-3" >&2
  exit 1
fi
echo "OK: binary guards passed"
