#!/usr/bin/env python3
"""Build the unsigned ARM64 driver and Media Foundation verification tool on Linux."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('samples', type=Path, help='Microsoft Windows-driver-samples checkout')
parser.add_argument('kits', type=Path, help='Directory containing the three extracted NuGet packages')
parser.add_argument('output', type=Path, help='New output directory')
args = parser.parse_args()
here = Path(__file__).resolve().parent
build = args.output.resolve()
if subprocess.check_output(['git', '-C', args.samples, 'rev-parse', 'HEAD'], text=True).strip() != 'bc620750290b6bd463a8168ade5e54255ab9cac7':
    parser.error('Use the documented Windows-driver-samples revision')
build.mkdir(parents=True, exist_ok=False)
sample = build / 'avshws'
shutil.copytree(args.samples / 'avstream/avshws', sample)
for name in ['avshws.h', 'capture.cpp', 'device.cpp', 'hwsim.cpp', 'purecall.c']:
    path = sample / name
    path.write_text(path.read_text())
subprocess.run(['patch', '-p1', '-i', here / 'avstream.patch'], cwd=sample, check=True)
kits = args.kits.resolve()
version = '10.0.26100.0'
wdk = kits / 'microsoft.windows.wdk.arm64/c'
sdk = kits / 'microsoft.windows.sdk.cpp/c'
sdk_lib = kits / 'microsoft.windows.sdk.cpp.arm64/c/um/arm64'
inc = sdk / 'Include' / version
km = wdk / 'Include' / version / 'km'
roots = []
for tree in [inc, km.parent]:
    for directory in [tree, *(p for p in tree.rglob('*') if p.is_dir())]:
        roots.append(dict(type='directory', name=str(directory), contents=[
            {'type': 'file', 'name': f.name, 'external-contents': str(f)}
            for f in directory.iterdir() if f.is_file()]))
overlay = build / 'kit-headers.json'
overlay.write_text(json.dumps({'version': 0, 'case-sensitive': 'false', 'roots': roots}))
cc = ['clang-cl', '--target=aarch64-pc-windows-msvc', '/nologo', '/c', '/O2',
      '/GR-', '/D_ARM64_', '/D_WIN32_WINNT=0x0A00', '-Xclang', '-ivfsoverlay', '-Xclang', overlay]
def compile_one(source, flags, includes):
    obj = build / (source.stem + '.obj')
    subprocess.run(cc + flags + ['/imsvc' + str(p) for p in includes] +
                   ['/Fo' + str(obj), str(source)], check=True)
    return str(obj)
objects = [compile_one(source, ['/kernel', '/Zp8', '/DARM64', '/D_KERNEL_MODE', '/D_WIN64',
                                '/DNTDDI_VERSION=0x0A00000C'],
                       [km, km/'crt', inc/'shared', inc/'ucrt', km.parent/'shared'])
           for source in [*(sample / f for f in ['capture.cpp', 'device.cpp', 'filter.cpp',
                          'hwsim.cpp', 'image.cpp', 'purecall.c']), here/'media-config.cpp']]
pkg = build / 'pkg'
pkg.mkdir()
subprocess.run(['lld-link', '/out:' + str(pkg/'viomedia.sys'), '/subsystem:native,1.10',
                '/driver:wdm', '/osversion:10.0', '/tsaware:no', '/fixed:no', '/dynamicbase',
                '/entry:GsDriverEntry', '/nodefaultlib', '/libpath:' + str(wdk/'Lib'/version/'km/ARM64'),
                *objects, 'ntoskrnl.lib', 'ks.lib', 'hal.lib', 'bufferoverflowfastfailk.lib'], check=True)
(pkg/'viomedia.inf').write_text((here/'viomedia.inf').read_text().replace('\n', '\r\n'), encoding='utf-16')
obj = compile_one(here/'preview.cpp', ['/GS-', '/DWINAPI_FAMILY=WINAPI_FAMILY_DESKTOP_APP'],
                  [inc/'um', inc/'shared', km/'crt', inc/'ucrt'])
subprocess.run(['lld-link','/subsystem:console','/entry:mainCRTStartup','/nodefaultlib',
                '/out:' + str(build/'verify-video.exe'), '/libpath:' + str(sdk_lib), obj,
                'kernel32.Lib','Ole32.Lib','User32.Lib','Mf.lib','Mfplat.lib','mfreadwrite.lib','mfuuid.lib'],check=True)
