# Third-party notices

The root MIT license covers the original workstation scripts, templates and documentation. The bundled upstream code and patches carry the terms listed below. Keep the license files and the copyright and author notices in the source when redistributing them.

| Component | Origin and changes | License notice |
|---|---|---|
| BlurCam | The Python worker in `media/blurcam/` derives from jolehuit’s linux-blurcam. It includes the reference host’s capture, inference and model-cache changes. [Upstream project](https://github.com/jolehuit/linux-blurcam) | Copyright 2025 jolehuit. [MIT license](media/blurcam/LICENSE) |
| QEMU USB webcam patch | The patch adapts USB Video Class emulation and Linux V4L2 capture for the guest. The UVC implementation credits 9elements GmbH (2024), Bytedance, Inc. (2021), David Milosevic, Marcello Sylvester Bauer and zhenwei pi. [QEMU fork at the recipe revision](https://github.com/steelbrain/qemu-reims-vgpu/tree/d9f7889ea4c3615377a4c4d36d79a43dcc5cfa29) | The UVC source specifies GPL-2.0-or-later. Preserve the file-level notices when applying the patch. [QEMU COPYING](patches/camera/COPYING) |
| VirtIO display helper patch | Changes active-display selection and resize handling in viogpuap. [Upstream driver revision](https://github.com/virtio-win/kvm-guest-drivers-windows/tree/47e330f26153619255c3190c6aa8810cd9e7b7fd) | The four patched files credit Red Hat, Inc. (2021–2022) and Vadim Rozenfeld and carry the [BSD 3-Clause file notice](patches/display/LICENSE.viogpuap). See also the [repository-level notice](patches/display/LICENSE). |
| SPICE clipboard patch | Changes the minimum clipboard message sizes in spice-common’s `common/agent.c`, used by the pinned Windows agent build. [Patched upstream file](https://gitlab.freedesktop.org/spice/spice-common/-/blob/05c0c26839e88e6d0cc5452f49c40e38543c8f97/common/agent.c) | Copyright 2020 Red Hat, Inc. [LGPL-2.1-or-later](patches/clipboard/COPYING.spice-common). The separate [Windows agent](https://github.com/eshtek/vd_agent/tree/ee66f6acef4fd3cdc031a924da1eee89fa15725a) has its own [COPYING](patches/clipboard/COPYING). |

Users obtain Windows, enterprise client installers, firmware, drivers and the optional segmentation model separately under their respective terms.
