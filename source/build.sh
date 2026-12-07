#!/bin/bash
# =============================================================================
# Cardputer ADV —— MicroPython Shell + MP3 播放器 固件构建脚本（中文版）
# =============================================================================
# 用法：
#   1) 先安装并 source ESP-IDF v5.4.2 的环境（见 README.md / 编译说明.md）：
#        . $IDF_PATH/export.sh
#   2) 本脚本会自行推导路径，直接在仓库根目录运行：
#        ./build.sh
# 说明：脚本不依赖任何固定的绝对路径，可放到任意目录 / 任意机器编译。
# =============================================================================
set -o pipefail

# --- 仓库根目录（脚本所在目录），所有路径都相对它推导 ---
ROOT="$(cd "$(dirname "$0")" && pwd)"
MPY_DIR="$ROOT/micropython"
USER_MODULES="$ROOT/usermods/allmods/micropython.cmake"

# --- ESP-IDF 路径：优先用环境变量，否则尝试常见位置 ---
if [ -z "$IDF_PATH" ]; then
  for c in "$HOME/esp/esp-idf" "/opt/esp/idf" "$HOME/esp-idf"; do
    [ -f "$c/tools/idf.py" ] && export IDF_PATH="$c" && break
  done
fi
if [ -z "$IDF_PATH" ] || [ ! -f "$IDF_PATH/tools/idf.py" ]; then
  echo "错误：找不到 ESP-IDF。请先安装 ESP-IDF v5.4.2 并设置 IDF_PATH。"
  exit 1
fi

# --- 先把 IDF_TOOLS_PATH 指到工具链根目录（默认 ~/.espressif）---
export IDF_TOOLS_PATH="${IDF_TOOLS_PATH:-$HOME/.espressif}"

# --- 加载 ESP-IDF 环境（把 venv python / 交叉编译器加入 PATH）---
# 注意：idf.py 必须在 ESP-IDF 环境里运行，否则会报 esp_idf_monitor / 编译器找不到。
if [ -f "$IDF_PATH/export.sh" ]; then
  . "$IDF_PATH/export.sh" >/dev/null 2>&1 || true
fi

# --- 兜底：手动把 xtensa 交叉编译器与 venv 加入 PATH（export.sh 未设置时）---
for bindir in "$IDF_TOOLS_PATH"/tools/xtensa-esp-elf/*/bin; do
  [ -x "$bindir/xtensa-esp32s3-elf-gcc" ] && export PATH="$bindir:$PATH" && break
done

# --- 推导 Python：优先 ESP-IDF venv，找不到再退回系统 python3 ---
if [ -z "$IDF_PYTHON_ENV_PATH" ]; then
  for d in "$IDF_TOOLS_PATH"/python_env/idf*_env; do
    [ -x "$d/bin/python" ] && export IDF_PYTHON_ENV_PATH="$d" && break
  done
fi
PY="${IDF_PYTHON_ENV_PATH:+$IDF_PYTHON_ENV_PATH/bin/}python"
command -v "$PY" >/dev/null 2>&1 || PY=python3

echo "IDF_PATH     = $IDF_PATH"
echo "MicroPython  = $MPY_DIR"
echo "USER_C_MODULES = $USER_MODULES"
echo "BOARD        = M5STACK_CARDPUTER_ADV (中文版)"

cd "$MPY_DIR/ports/esp32" || exit 1
"$PY" "$IDF_PATH/tools/idf.py" \
  -D MICROPY_BOARD=M5STACK_CARDPUTER_ADV \
  -D MICROPY_ROM_TEXT_COMPRESSION=OFF \
  -D USER_C_MODULES="$USER_MODULES" \
  build
