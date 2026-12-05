#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
static bool play;
static void print(const char* s) { DWORD written; WriteFile(GetStdHandle(play ? STD_ERROR_HANDLE : STD_OUTPUT_HANDLE),s,lstrlenA(s),&written,nullptr); }
static void number(DWORD n){char out[11]="00000000\r\n";for(int i=7;i>=0;--i){out[i]="0123456789abcdef"[n&15];n>>=4;}print(out);}
#define CHECK(call) do { HRESULT h=(call); if(FAILED(h)){print(#call " failed ");number(h);return 2;} } while(0)
static int capture(){
    CHECK(CoInitializeEx(nullptr,COINIT_MULTITHREADED));CHECK(MFStartup(MF_VERSION));
    IMFAttributes* attr=nullptr;CHECK(MFCreateAttributes(&attr,1));
    CHECK(attr->SetGUID(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE,MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID));
    IMFActivate** devices=nullptr;UINT32 count=0;CHECK(MFEnumDeviceSources(attr,&devices,&count));
    IMFMediaSource* camera=nullptr;
    for(UINT32 i=0;i<count;i++){WCHAR name[128];UINT32 len;
        if(SUCCEEDED(devices[i]->GetString(MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME,name,128,&len)) && !lstrcmpW(name,L"FaceTime HD via VirtIO (lab)")){
            CHECK(devices[i]->ActivateObject(IID_PPV_ARGS(&camera)));break;}}
    if(!camera){print("Camera missing\r\n");return 3;}
    IMFSourceReader* reader=nullptr;CHECK(MFCreateSourceReaderFromMediaSource(camera,nullptr,&reader));
    IMFMediaType* native=nullptr;CHECK(reader->GetNativeMediaType(MF_SOURCE_READER_FIRST_VIDEO_STREAM,0,&native));
    CHECK(reader->SetCurrentMediaType(MF_SOURCE_READER_FIRST_VIDEO_STREAM,nullptr,native));
    GUID subtype;CHECK(native->GetGUID(MF_MT_SUBTYPE,&subtype));print("Native format ");number(subtype.Data1);
    unsigned frames=0;while(play || frames<75){
        DWORD stream,flags;LONGLONG pts;IMFSample* sample=nullptr;
        CHECK(reader->ReadSample(MF_SOURCE_READER_FIRST_VIDEO_STREAM,0,&stream,&flags,&pts,&sample));
        if(flags & (MF_SOURCE_READERF_ERROR|MF_SOURCE_READERF_ENDOFSTREAM))return 4;
        if(!sample)continue;
        IMFMediaBuffer* buf=nullptr;CHECK(sample->ConvertToContiguousBuffer(&buf));BYTE* data;DWORD max,len;
        CHECK(buf->Lock(&data,&max,&len));if(len!=640*480*2){print("unexpected byte count ");number(len);return 5;}
        DWORD hash=2166136261u;for(DWORD i=0;i<len;i++)hash=(hash^data[i])*16777619u;
        if (play) {
            DWORD sent=0;
            while(sent<len){DWORD part=0;if(!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),data+sent,len-sent,&part,nullptr)||!part)return 0;sent+=part;}
        } else {print("frame ");number(hash);}
        buf->Unlock();buf->Release();sample->Release();++frames;
    }
    reader->Release();camera->Shutdown();camera->Release();MFShutdown();CoUninitialize();return 0;
}
extern "C" void mainCRTStartup(){char mode[8];play=GetEnvironmentVariableA("LIVE_PREVIEW",mode,sizeof(mode))>0;ExitProcess(capture());}
