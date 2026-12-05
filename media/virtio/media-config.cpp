// Read the VirtIO PCI device-specific capability using only PnP-assigned MMIO.
#include <wdm.h>

static NTSTATUS ReadConfig(PDEVICE_OBJECT lower, UCHAR (&bytes)[256])
{
    KEVENT event;
    IO_STATUS_BLOCK completion = {};
    KeInitializeEvent(&event, NotificationEvent, FALSE);
    PIRP irp = IoBuildSynchronousFsdRequest(IRP_MJ_PNP, lower, nullptr, 0,
                                            nullptr, &event, &completion);
    if (!irp) return STATUS_INSUFFICIENT_RESOURCES;
    irp->IoStatus.Status = STATUS_NOT_SUPPORTED;
    auto stack = IoGetNextIrpStackLocation(irp);
    stack->MinorFunction = IRP_MN_READ_CONFIG;
    stack->Parameters.ReadWriteConfig.WhichSpace = PCI_WHICHSPACE_CONFIG;
    stack->Parameters.ReadWriteConfig.Buffer = bytes;
    stack->Parameters.ReadWriteConfig.Offset = 0;
    stack->Parameters.ReadWriteConfig.Length = sizeof(bytes);
    auto status = IoCallDriver(lower, irp);
    if (status == STATUS_PENDING) {
        KeWaitForSingleObject(&event, Executive, KernelMode, FALSE, nullptr);
        status = completion.Status;
    }
    if (NT_SUCCESS(status) && completion.Information != sizeof(bytes))
        return STATUS_DEVICE_DATA_ERROR;
    return status;
}

static ULONG U32(const UCHAR* p)
{
    ULONG result;
    RtlCopyMemory(&result, p, sizeof(result));
    return result;
}

#include "live-stream.inc"

extern "C" NTSTATUS ProbeMediaConfig(PDEVICE_OBJECT lower, PDEVICE_OBJECT pdo,
                                     PCM_RESOURCE_LIST raw, PCM_RESOURCE_LIST translated)
{
    UCHAR pci[256] = {};
    auto status = ReadConfig(lower, pci);
    if (!NT_SUCCESS(status)) return status;
    if (!raw || !translated || raw->Count != 1 || translated->Count != 1)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    auto& bus = raw->List[0].PartialResourceList;
    auto& host = translated->List[0].PartialResourceList;
    if (bus.Count != host.Count) return STATUS_DEVICE_CONFIGURATION_ERROR;
    for (ULONG cap = pci[0x34], n = 0; cap >= 0x40 && cap <= 0xfc && n < 48;
         cap = pci[cap+1], ++n) {
        if ((cap & 3) || cap > 240 || pci[cap] != 9 || pci[cap+3] != 4 ||
            pci[cap+2] < 16 || pci[cap+4] > 5) continue;
        const ULONG bar = pci[cap+4], low = U32(pci+0x10+4*bar);
        if ((low & 1) || (low & 6) == 6) continue;
        ULONGLONG addr = low & ~15u;
        if ((low & 6) == 4) {
            if (bar == 5) continue;
            addr |= static_cast<ULONGLONG>(U32(pci+0x14+4*bar)) << 32;
        }
        const ULONG offset = U32(pci+cap+8);
        if (U32(pci+cap+12) < 40) continue;
        for (ULONG i = 0; i < bus.Count; ++i) {
            const auto& r = bus.PartialDescriptors[i];
            const auto& t = host.PartialDescriptors[i];
            if (r.Type != CmResourceTypeMemory || t.Type != CmResourceTypeMemory ||
                static_cast<ULONGLONG>(r.u.Memory.Start.QuadPart) != addr ||
                t.u.Memory.Length < 40 || offset > t.u.Memory.Length-40) continue;
            auto pa = t.u.Memory.Start;
            pa.QuadPart += offset;
            auto mapped = static_cast<PUCHAR>(MmMapIoSpaceEx(pa, 40, PAGE_READONLY|PAGE_NOCACHE));
            if (!mapped) return STATUS_INSUFFICIENT_RESOURCES;
            UCHAR config[40];
            for (unsigned j=0; j<sizeof(config); ++j) config[j]=READ_REGISTER_UCHAR(mapped+j);
            MmUnmapIoSpace(mapped, sizeof(config));
            HANDLE key;
            status = IoOpenDeviceRegistryKey(pdo, PLUGPLAY_REGKEY_DEVICE, KEY_SET_VALUE, &key);
            if (!NT_SUCCESS(status)) return status;
            UNICODE_STRING name = RTL_CONSTANT_STRING(L"VirtioMediaConfig");
            status = ZwSetValueKey(key,&name,0,REG_BINARY,config,sizeof(config));
            if (RtlCompareMemory(config+8,"simple_device",14)==14) ConfigureCamera(pci,pdo,raw,translated);
            ZwClose(key);
            return status;
        }
    }
    return STATUS_DEVICE_CONFIGURATION_ERROR;
}
