#include "haze_screenshot.h"
#include <shlobj.h>
#include <wincodec.h>
#include <wrl/client.h>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <string>
#include <thread>
#include <vector>

using Microsoft::WRL::ComPtr;

namespace {
std::atomic<bool> requested{false};
std::atomic<int> in_flight{0};
constexpr int max_in_flight=2;

std::string narrow(const std::wstring& text) {
    if (text.empty()) return {};
    const int size=WideCharToMultiByte(CP_UTF8,0,text.c_str(),int(text.size()),nullptr,0,nullptr,nullptr);
    std::string out(size_t(size),'\0');
    WideCharToMultiByte(CP_UTF8,0,text.c_str(),int(text.size()),out.data(),size,nullptr,nullptr);
    return out;
}
// The notice font has capitals, digits, space and . : / - ( ).
std::string notice_text(const std::wstring& text) {
    std::string out;
    for (wchar_t c:text) {
        if (c>=L'a' && c<=L'z') c=wchar_t(c-L'a'+L'A');
        out+=(c<128 && (iswalnum(c) || wcschr(L" .:/-()",c))) ? char(c) : ' ';
    }
    return out.size()>40 ? out.substr(out.size()-40) : out;
}
bool make_directory(const std::wstring& directory) {
    const int result=SHCreateDirectoryExW(nullptr,directory.c_str(),nullptr);
    return result==ERROR_SUCCESS || result==ERROR_ALREADY_EXISTS || result==ERROR_FILE_EXISTS;
}
// Opaque 24-bit PNG: the backbuffer's alpha is not meaningful.
HRESULT write_png(const std::wstring& path,const uint8_t* rgba,uint32_t width,uint32_t height) {
    ComPtr<IWICImagingFactory> factory;
    HRESULT hr=CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&factory));
    ComPtr<IWICStream> stream;
    if (SUCCEEDED(hr)) hr=factory->CreateStream(&stream);
    if (SUCCEEDED(hr)) hr=stream->InitializeFromFilename(path.c_str(),GENERIC_WRITE);
    ComPtr<IWICBitmapEncoder> encoder;
    if (SUCCEEDED(hr)) hr=factory->CreateEncoder(GUID_ContainerFormatPng,nullptr,&encoder);
    if (SUCCEEDED(hr)) hr=encoder->Initialize(stream.Get(),WICBitmapEncoderNoCache);
    ComPtr<IWICBitmapFrameEncode> frame;
    if (SUCCEEDED(hr)) hr=encoder->CreateNewFrame(&frame,nullptr);
    if (SUCCEEDED(hr)) hr=frame->Initialize(nullptr);
    if (SUCCEEDED(hr)) hr=frame->SetSize(width,height);
    WICPixelFormatGUID format=GUID_WICPixelFormat24bppBGR;
    if (SUCCEEDED(hr)) hr=frame->SetPixelFormat(&format);
    if (SUCCEEDED(hr) && format!=GUID_WICPixelFormat24bppBGR) hr=WINCODEC_ERR_UNSUPPORTEDPIXELFORMAT;
    if (SUCCEEDED(hr)) {
        const UINT stride=width*3;
        std::vector<uint8_t> row(stride);
        for (uint32_t y=0;y<height && SUCCEEDED(hr);++y) {
            const uint8_t* in=rgba+size_t(y)*width*4;
            for (uint32_t x=0;x<width;++x) { row[x*3]=in[x*4+2]; row[x*3+1]=in[x*4+1]; row[x*3+2]=in[x*4]; }
            hr=frame->WritePixels(1,stride,stride,row.data());
        }
    }
    if (SUCCEEDED(hr)) hr=frame->Commit();
    if (SUCCEEDED(hr)) hr=encoder->Commit();
    return hr;
}
void save(uint8_t* rgba,uint32_t width,uint32_t height) {
    const HRESULT com=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    const auto directory=haze_screenshot_directory();
    SYSTEMTIME now; GetLocalTime(&now);
    std::wstring path,name;
    HRESULT hr=E_FAIL;
    if (directory.empty() || !make_directory(directory)) {
        std::fprintf(stderr,"[screenshot] Cannot create %s\n",narrow(directory).c_str());
        haze_overlay_notice("SCREENSHOT FAILED","CANNOT CREATE THE SCREENSHOT FOLDER");
    } else {
        for (unsigned attempt=1;attempt<100;++attempt) {
            name=haze_screenshot_name(now,attempt); path=directory+L"\\"+name;
            if (GetFileAttributesW(path.c_str())==INVALID_FILE_ATTRIBUTES) break;
        }
        hr=write_png(path,rgba,width,height);
        if (SUCCEEDED(hr)) {
            std::fprintf(stderr,"[screenshot] Saved %ux%u %s\n",width,height,narrow(path).c_str());
            haze_overlay_notice(std::getenv("HAZE_SCREENSHOT_DIR") ? "SCREENSHOT SAVED" : "SCREENSHOT SAVED TO PICTURES/HAZE RECOMP",
                                notice_text(name).c_str());
        } else {
            DeleteFileW(path.c_str());
            std::fprintf(stderr,"[screenshot] Cannot write %s (0x%08lX)\n",narrow(path).c_str(),(unsigned long)hr);
            haze_overlay_notice("SCREENSHOT FAILED","CANNOT WRITE THE IMAGE FILE");
        }
    }
    std::free(rgba);
    if (SUCCEEDED(com)) CoUninitialize();
    in_flight.fetch_sub(1);
}
}

std::wstring haze_screenshot_directory() {
    if (const wchar_t* override=_wgetenv(L"HAZE_SCREENSHOT_DIR"); override && *override) return override;
    PWSTR pictures=nullptr;
    std::wstring directory;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Pictures,KF_FLAG_CREATE,nullptr,&pictures)))
        directory=std::wstring(pictures)+L"\\Haze Recomp";
    CoTaskMemFree(pictures);
    return directory;
}
std::wstring haze_screenshot_name(const SYSTEMTIME& t,unsigned attempt) {
    wchar_t name[64];
    std::swprintf(name,64,L"Haze %04u-%02u-%02u %02u-%02u-%02u",t.wYear,t.wMonth,t.wDay,t.wHour,t.wMinute,t.wSecond);
    std::wstring out=name;
    if (attempt>1) out+=L" ("+std::to_wstring(attempt)+L")";
    return out+L".png";
}
extern "C" void haze_screenshot_request(void) { requested.store(true); }
extern "C" int haze_screenshot_take_request(void) {
    // Diagnostics: HAZE_SCREENSHOT_TRIGGER=<file> takes one screenshot each
    // time the file appears (it is deleted), so scripted runs with the window
    // in the background can capture what is presented.
    static const wchar_t* trigger=_wgetenv(L"HAZE_SCREENSHOT_TRIGGER");
    if (trigger && *trigger && GetFileAttributesW(trigger)!=INVALID_FILE_ATTRIBUTES && DeleteFileW(trigger))
        requested.store(true);
    return requested.exchange(false) ? 1 : 0;
}
extern "C" void haze_screenshot_save(uint8_t* rgba,uint32_t width,uint32_t height) {
    if (!rgba) { haze_overlay_notice("SCREENSHOT FAILED","NOT ENOUGH MEMORY"); return; }
    if (in_flight.fetch_add(1)>=max_in_flight) {
        in_flight.fetch_sub(1); std::free(rgba);
        haze_overlay_notice("SCREENSHOT SKIPPED","EARLIER SCREENSHOTS ARE STILL SAVING");
        return;
    }
    std::thread(save,rgba,width,height).detach();
}
