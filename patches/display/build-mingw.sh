#!/usr/bin/env bash
# Build just the user-mode viogpuap helper; no Windows SDK or host installs.
set -euo pipefail
[[ $# == 3 ]] || { echo 'Usage: build-mingw.sh LLVM_MINGW WINE_INCLUDE PATCHED_VIRTIO_SOURCE' >&2; exit 2; }
cc="$(realpath "$1")/bin/aarch64-w64-mingw32-clang++"
headers=$(realpath "$2")
src=$(realpath "$3/viogpu")
output=$PWD/viogpuap.exe
cd "$src"
# Upstream uses two MSVC annotation macros and a wide debug location name.
# Keep only Windows system DLL dependencies, including the built-in UCRT.
"$cc" -std=c++17 -O2 -s -static -municode -fms-extensions \
    -DUNICODE -D_UNICODE -DNDEBUG '-D__FUNCTIONW__=_CRT_WIDE(__FILE__)' -D__in= '-D__in_ecount(x)=' \
    -I"$headers" -Ishared shared/{log,pipe}.cpp viogpuap/{GpuAdapter,GpuAdaptersMgr,viogpuap}.cpp \
    -o "$output" -luser32 -lgdi32 -ladvapi32 -luuid
