#!/usr/bin/env bash
set -euo pipefail
sdk=$(realpath "${1:?Pass the xwin splat directory}")
agent=$(realpath "${2:?Pass the patched vd_agent source directory}")
cat > config.h <<'CONFIG'
#define BUILD_YEAR "2026"
#define RC_PRODUCTVERSION 0, 10, 0, 0
#define RC_PRODUCTVERSION_STR "0.10.0"
CONFIG
flags=(
    --target=aarch64-pc-windows-msvc /nologo /c /O2 /MT
    /DUNICODE /D_UNICODE /DOLDMSVCRT /DWINVER=0x0601 /DG_DEPRECATED=
    -Wno-pragma-pack -Wno-deprecated-declarations
    -imsvc "$sdk/crt/include" -imsvc "$sdk/sdk/include/ucrt"
    -imsvc "$sdk/sdk/include/shared" -imsvc "$sdk/sdk/include/um"
    -imsvc "$sdk/sdk/include/winrt"
    -I . /clang:-iquote /clang:"$agent/common" -I "$agent/spice-protocol" -I "$agent/spice-common"
)
clang-cl "${flags[@]}" "$agent/spice-common/common/agent.c"
clang-cl "${flags[@]}" /EHsc /std:c++17 "$agent/common/vdcommon.cpp" "$agent/common/vdlog.cpp" \
    "$agent/vdagent/"{display_configuration,desktop_layout,display_setting,file_xfer,vdagent,as_user,image,imagepng,shell}.cpp
lld-link /out:vdagent.exe /subsystem:windows \
    /libpath:"$sdk/crt/lib/aarch64" /libpath:"$sdk/sdk/lib/ucrt/aarch64" /libpath:"$sdk/sdk/lib/um/aarch64" \
    agent.obj vdcommon.obj vdlog.obj display_configuration.obj desktop_layout.obj display_setting.obj \
    file_xfer.obj vdagent.obj as_user.obj image.obj imagepng.obj shell.obj \
    kernel32.lib user32.lib gdi32.lib advapi32.lib shell32.lib windowscodecs.lib wtsapi32.lib \
    uuid.lib ole32.lib oleaut32.lib mpr.lib shlwapi.lib comsuppw.lib
