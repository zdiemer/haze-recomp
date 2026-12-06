// Screenshot files: naming, folder override, the PNG written by the worker
// (opaque 24-bit, exact pixels, RGBA input order) and the notices it posts.
#include "../port/haze_screenshot.cpp"
#include <cassert>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <mutex>
#pragma comment(lib,"shell32.lib")
#pragma comment(lib,"ole32.lib")
#pragma comment(lib,"windowscodecs.lib")

static std::mutex notice_mutex;
static std::string notices;
extern "C" void haze_overlay_notice(const char* first,const char* second) {
    std::lock_guard lock(notice_mutex); notices+=std::string(first)+"|"+second+"\n";
}
static std::string take_notices() { std::lock_guard lock(notice_mutex); auto out=notices; notices.clear(); return out; }

int main() {
    SYSTEMTIME t{}; t.wYear=2026; t.wMonth=12; t.wDay=5; t.wHour=9; t.wMinute=4; t.wSecond=3;
    assert(haze_screenshot_name(t,1)==L"Haze 2026-12-05 09-04-03.png");
    assert(haze_screenshot_name(t,3)==L"Haze 2026-12-05 09-04-03 (3).png");
    assert(!haze_screenshot_take_request());
    haze_screenshot_request(); haze_screenshot_request();
    assert(haze_screenshot_take_request() && !haze_screenshot_take_request());

    const auto folder=std::filesystem::temp_directory_path()/("haze-screenshot-test-"+std::to_string(GetCurrentProcessId()));
    std::filesystem::remove_all(folder);
    _wputenv_s(L"HAZE_SCREENSHOT_DIR",folder.c_str());
    assert(haze_screenshot_directory()==folder.wstring());
    // 3x2 RGBA: red, green, blue / white, black, grey; alpha is ignored.
    const uint8_t pixels[]={255,0,0,7, 0,255,0,7, 0,0,255,7, 255,255,255,0, 0,0,0,0, 128,64,32,255};
    auto* rgba=(uint8_t*)std::malloc(sizeof pixels); std::memcpy(rgba,pixels,sizeof pixels);
    haze_screenshot_save(rgba,3,2);
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(10);
    std::string seen;
    while ((seen=take_notices()).empty() && std::chrono::steady_clock::now()<deadline) Sleep(10);
    assert(seen.rfind("SCREENSHOT SAVED|HAZE ",0)==0 && seen.find(".PNG")!=std::string::npos);
    std::vector<std::filesystem::path> files;
    for (const auto& entry:std::filesystem::directory_iterator(folder)) files.push_back(entry.path());
    assert(files.size()==1 && files[0].filename().wstring().rfind(L"Haze ",0)==0);

    CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    {
        ComPtr<IWICImagingFactory> factory;
        assert(SUCCEEDED(CoCreateInstance(CLSID_WICImagingFactory,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&factory))));
        ComPtr<IWICBitmapDecoder> decoder;
        assert(SUCCEEDED(factory->CreateDecoderFromFilename(files[0].c_str(),nullptr,GENERIC_READ,WICDecodeMetadataCacheOnLoad,&decoder)));
        ComPtr<IWICBitmapFrameDecode> frame; assert(SUCCEEDED(decoder->GetFrame(0,&frame)));
        UINT w=0,h=0; frame->GetSize(&w,&h); assert(w==3 && h==2);
        WICPixelFormatGUID format{}; frame->GetPixelFormat(&format); assert(format==GUID_WICPixelFormat24bppBGR);
        uint8_t bgr[18]{}; assert(SUCCEEDED(frame->CopyPixels(nullptr,9,sizeof bgr,bgr)));
        for (int i=0;i<6;++i)
            assert(bgr[i*3]==pixels[i*4+2] && bgr[i*3+1]==pixels[i*4+1] && bgr[i*3+2]==pixels[i*4]);
    }
    CoUninitialize();

    // An unwritable folder (an existing file) reports failure and leaves nothing.
    const auto blocker=folder/"blocked";
    { FILE* f=_wfopen(blocker.c_str(),L"wb"); assert(f); std::fclose(f); }
    _wputenv_s(L"HAZE_SCREENSHOT_DIR",(blocker/"inner").c_str());
    rgba=(uint8_t*)std::malloc(sizeof pixels); std::memcpy(rgba,pixels,sizeof pixels);
    haze_screenshot_save(rgba,3,2);
    while ((seen=take_notices()).empty() && std::chrono::steady_clock::now()<deadline+std::chrono::seconds(10)) Sleep(10);
    assert(seen=="SCREENSHOT FAILED|CANNOT CREATE THE SCREENSHOT FOLDER\n");
    while (in_flight.load()) Sleep(10);
    std::filesystem::remove_all(folder);
    std::printf("Screenshot naming, folder override, PNG pixels and failure notices passed.\n");
    return 0;
}
