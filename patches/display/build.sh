#!/usr/bin/env bash
set -euo pipefail
sdk=$(realpath "${1:?Pass the xwin splat directory}")
src=$(realpath "${2:?Pass the VirtIO source tree}/viogpu")
clang-cl --target=aarch64-pc-windows-msvc /nologo /c /O2 /MT /EHsc /std:c++17 /DNDEBUG /DUNICODE /D_UNICODE -Wno-ignored-attributes \
    -imsvc "$sdk/crt/include" -imsvc "$sdk/sdk/include/ucrt" \
    -imsvc "$sdk/sdk/include/shared" -imsvc "$sdk/sdk/include/um" -I "$src/shared" \
    "$src/shared/log.cpp" "$src/shared/pipe.cpp" "$src/viogpuap/GpuAdapter.cpp" \
    "$src/viogpuap/GpuAdaptersMgr.cpp" "$src/viogpuap/viogpuap.cpp"
lld-link /out:viogpuap.exe /subsystem:console \
    /libpath:"$sdk/crt/lib/aarch64" /libpath:"$sdk/sdk/lib/ucrt/aarch64" /libpath:"$sdk/sdk/lib/um/aarch64" \
    log.obj pipe.obj GpuAdapter.obj GpuAdaptersMgr.obj viogpuap.obj user32.lib gdi32.lib advapi32.lib kernel32.lib
