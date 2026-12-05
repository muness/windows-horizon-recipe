// Single-shot validation of the upstream simple-capture device, at PASSIVE_LEVEL.
// Split queues each have one outstanding chain. Polling is bounded for the lab test.
struct MediaRange { PHYSICAL_ADDRESS start; ULONGLONG size; ULONG multiplier; };
static MediaRange MediaCapability(const UCHAR *pci, PCM_RESOURCE_LIST raw,
                                  PCM_RESOURCE_LIST translated, UCHAR kind)
{
    MediaRange empty = {};
    auto& bus = raw->List[0].PartialResourceList;
    auto& cpu = translated->List[0].PartialResourceList;
    for (ULONG c=pci[0x34], n=0; c>=64 && c<=252 && n<48; c=pci[c+1],++n) {
        if ((c&3) || c>240 || pci[c]!=9 || pci[c+3]!=kind || pci[c+2]<16) continue;
        ULONG bar=pci[c+4];
        if (bar>5) continue;
        ULONG low=U32(pci+16+4*bar);
        if (low&1) continue;
        ULONGLONG address=low&~15u;
        if ((low&6)==4 && bar<5) address |= ULONGLONG(U32(pci+20+4*bar))<<32;
        ULONGLONG offset=U32(pci+c+8), length=U32(pci+c+12);
        if (kind==8) {
            if (pci[c+2]<24 || c>232 || pci[c+5]!=0) continue;
            offset|=ULONGLONG(U32(pci+c+16))<<32;
            length|=ULONGLONG(U32(pci+c+20))<<32;
        }
        for (ULONG i=0;i<bus.Count && i<cpu.Count;++i) {
            auto& r=bus.PartialDescriptors[i]; auto& t=cpu.PartialDescriptors[i];
            if (r.Type!=CmResourceTypeMemory && r.Type!=CmResourceTypeMemoryLarge) continue;
            if (t.Type!=CmResourceTypeMemory && t.Type!=CmResourceTypeMemoryLarge) continue;
            if (ULONGLONG(r.u.Memory.Start.QuadPart)!=address) continue;
            PHYSICAL_ADDRESS base={};
            ULONGLONG bytes=RtlCmDecodeMemIoResource(&t,(PULONGLONG)&base.QuadPart);
            if (offset>bytes || length>bytes-offset) continue;
            base.QuadPart+=offset;
            ULONG mult=0;
            if (kind==2 && c<=236 && pci[c+2]>=20) mult=U32(pci+c+16);
            return {base,length,mult};
        }
    }
    return empty;
}

struct Descriptor { ULONGLONG address; ULONG length; USHORT flags,next; };
struct MediaQueue {
    Descriptor desc[8];
    USHORT flags,avail,ring[8],pad[2];
    volatile USHORT usedFlags,used;
    struct { ULONG id,length; } result[8];
};
struct MediaDma {
    MediaQueue queue[2];
    ULONG request[128],reply[256],event[256];
};
struct MediaProbe {
    PUCHAR common,notify; MediaRange notifyRange,shm; MediaDma *dma;
    PHYSICAL_ADDRESS logical; ULONG bell[2]; ULONG step;
    void byte(ULONG offset,UCHAR value) {WRITE_REGISTER_UCHAR(common+offset,value);}
    void word(ULONG offset,USHORT value) {WRITE_REGISTER_USHORT((PUSHORT)(common+offset),value);}
    void dword(ULONG offset,ULONG value) {WRITE_REGISTER_ULONG((PULONG)(common+offset),value);}
    USHORT readWord(ULONG offset) {return READ_REGISTER_USHORT((PUSHORT)(common+offset));}
    ULONGLONG addr(const void* p) {return logical.QuadPart+((const UCHAR*)p-(const UCHAR*)dma);}
    void setAddress(ULONG offset,const void* p) {ULONGLONG a=addr(p);dword(offset,ULONG(a));dword(offset+4,ULONG(a>>32));}
    static void pause() {LARGE_INTEGER delay;delay.QuadPart=-10000; KeDelayExecutionThread(KernelMode,FALSE,&delay);}
    bool setup() {
        byte(20,0); for (ULONG i=0;READ_REGISTER_UCHAR(common+20);++i) {if(i==250)return false;pause();}
        byte(20,3); dword(0,1);
        if (!(READ_REGISTER_ULONG((PULONG)(common+4))&1)) return false;
        dword(8,0);dword(12,0);dword(8,1);dword(12,1);byte(20,11);
        if (!(READ_REGISTER_UCHAR(common+20)&8)) return false;
        for (USHORT i=0;i<2;++i) {
            auto& q=dma->queue[i]; word(22,i);
            if(readWord(24)<8)return false;
            word(24,8); ULONGLONG offset=ULONGLONG(readWord(30))*notifyRange.multiplier;
            if(offset+2>notifyRange.size)return false;
            bell[i]=ULONG(offset);setAddress(32,q.desc);setAddress(40,&q.flags);
            setAddress(48,(const void*)&q.usedFlags);word(28,1);q.flags=1;
        }
        byte(20,15); return true;
    }
    void submit(USHORT i) {
        auto& q=dma->queue[i];
        q.ring[q.avail%8]=0;KeMemoryBarrier();++q.avail;KeMemoryBarrier();
        WRITE_REGISTER_USHORT((PUSHORT)(notify+bell[i]),i);
    }
    bool completed(USHORT i,ULONG minLen) {
        auto& q=dma->queue[i];
        for(ULONG retry=0;retry<1500;++retry) {
            if(q.used==q.avail){KeMemoryBarrier();auto& s=q.result[(q.avail-1)%8];return s.id==0 && s.length>=minLen;}
            pause();
        }
        return false;
    }
    bool command(ULONG bytes,ULONG minReply) {
        auto& q=dma->queue[0];RtlZeroMemory(dma->reply,sizeof(dma->reply));
        q.desc[0]={addr(dma->request),bytes,1,1};
        q.desc[1]={addr(dma->reply),sizeof(dma->reply),2,0};
        submit(0);return completed(0,minReply) && !dma->reply[0];
    }
    ULONG session, buffer[38];
    bool opened, streaming, mapped, queued;
    ULONGLONG shmOffset;
    PUCHAR frame;
    static constexpr ULONG bytes=640*480*2;
    bool start() {
        auto req=dma->request; auto rep=dma->reply;
        if(!setup())return false;
        req[0]=1;if(!command(8,16))return false;
        session=rep[2];opened=true;
        req[0]=3;req[2]=session;req[3]=8;req[4]=1;req[5]=9;req[6]=1;
        if(!command(36,28)||!rep[2])return false;
        RtlZeroMemory(req+4,sizeof(buffer));req[3]=9;req[5]=9;req[22]=1;
        if(!command(104,160))return false;
        RtlCopyMemory(buffer,rep+2,sizeof(buffer));
        if(buffer[23]<bytes)return false;
        req[0]=4;req[3]=0;req[4]=buffer[24];
        if(!command(20,24))return false;
        ULONGLONG len;RtlCopyMemory(&shmOffset,rep+2,8);RtlCopyMemory(&len,rep+4,8);
        mapped=true;
        if(len<bytes || shmOffset>shm.size || len>shm.size-shmOffset)return false;
        auto phys=shm.start;phys.QuadPart+=shmOffset;
        frame=(PUCHAR)MmMapIoSpaceEx(phys,bytes,PAGE_READONLY|PAGE_NOCACHE);
        if(!frame)return false;
        armEvent();makeQbuf();
        if(!command(168,8))return false;
        req[3]=18;req[4]=9;if(!command(20,8))return false;
        streaming=true;
        return true;
    }
    void armEvent() {
        dma->queue[1].desc[0]={addr(dma->event),sizeof(dma->event),2,0};
        submit(1);
    }
    void makeQbuf() {
        auto req=dma->request;
        req[0]=3;req[1]=0;req[2]=session;req[3]=15;
        RtlCopyMemory(req+4,buffer,sizeof(buffer));
    }
    bool copyFrame(PUCHAR out,ULONG size) {
        if(size!=bytes || !streaming)return false;
        auto& cq=dma->queue[0];auto& eq=dma->queue[1];
        if(cq.used!=cq.avail || eq.used!=eq.avail)return false;
        KeMemoryBarrier();
        if(cq.result[(cq.avail-1)%8].length<8 || dma->reply[0] ||
           eq.result[(eq.avail-1)%8].length<160 || dma->event[0]!=1 ||
           dma->event[1]!=session || dma->event[24]!=bytes)return false;
        READ_REGISTER_BUFFER_UCHAR(frame,out,bytes);
        armEvent();makeQbuf();
        cq.desc[0]={addr(dma->request),168,1,1};
        cq.desc[1]={addr(dma->reply),sizeof(dma->reply),2,0};
        submit(0);queued=true;
        return true;
    }
    void stop() {
        if(!dma || !common)return;
        auto req=dma->request;
        bool ready=!queued || completed(0,8);
        if(ready && streaming){req[0]=3;req[2]=session;req[3]=19;req[4]=9;ready=command(20,8);}
        if(frame){MmUnmapIoSpace(frame,bytes);frame=nullptr;}
        if(ready && mapped){req[0]=5;RtlCopyMemory(req+2,&shmOffset,8);ready=command(16,8);}
        if(ready && opened){
            req[0]=2;req[2]=session;req[3]=0;
            dma->queue[0].desc[0]={addr(req),16,0,0};submit(0);completed(0,0);
        }
        byte(20,0);
        while(READ_REGISTER_UCHAR(common+20))pause();
    }
};

// The clone exposes one camera. AVStream serializes pin ownership in AcquireHardwareResources.
static MediaRange commonRange,notifyRange,frameRange;
static PDEVICE_OBJECT cameraPdo;
static MediaProbe live;
static PDMA_ADAPTER adapter;
static void ConfigureCamera(const UCHAR* pci,PDEVICE_OBJECT pdo,PCM_RESOURCE_LIST raw,PCM_RESOURCE_LIST translated){
    commonRange=MediaCapability(pci,raw,translated,1);
    notifyRange=MediaCapability(pci,raw,translated,2);
    frameRange=MediaCapability(pci,raw,translated,8);
    cameraPdo=pdo;
}
extern "C" void StopLiveCamera() {
    live.stop();
    if(live.dma)adapter->DmaOperations->FreeCommonBuffer(adapter,sizeof(MediaDma),live.logical,live.dma,FALSE);
    if(adapter)adapter->DmaOperations->PutDmaAdapter(adapter);
    if(live.notify)MmUnmapIoSpace(live.notify,(SIZE_T)notifyRange.size);
    if(live.common)MmUnmapIoSpace(live.common,56);
    adapter=nullptr;RtlZeroMemory(&live,sizeof(live));
}
extern "C" bool StartLiveCamera() {
    if(!cameraPdo || commonRange.size<56 || notifyRange.size<2 || notifyRange.size>65536 || !frameRange.size)return false;
    live.notifyRange=notifyRange;live.shm=frameRange;
    live.common=(PUCHAR)MmMapIoSpaceEx(commonRange.start,56,PAGE_READWRITE|PAGE_NOCACHE);
    live.notify=(PUCHAR)MmMapIoSpaceEx(notifyRange.start,(SIZE_T)notifyRange.size,PAGE_READWRITE|PAGE_NOCACHE);
    DEVICE_DESCRIPTION d={};d.Version=DEVICE_DESCRIPTION_VERSION;d.Master=TRUE;d.ScatterGather=TRUE;
    d.Dma64BitAddresses=TRUE;d.InterfaceType=PCIBus;d.MaximumLength=sizeof(MediaDma);
    ULONG registers;adapter=IoGetDmaAdapter(cameraPdo,&d,&registers);
    if(adapter && live.common && live.notify){
        live.dma=(MediaDma*)adapter->DmaOperations->AllocateCommonBuffer(adapter,sizeof(MediaDma),&live.logical,FALSE);
        if(live.dma){RtlZeroMemory(live.dma,sizeof(MediaDma));if(live.start())return true;}
    }
    StopLiveCamera();return false;
}
extern "C" bool CopyLiveCamera(PUCHAR out,ULONG size){return live.copyFrame(out,size);}
