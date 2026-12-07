#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <crtdbg.h>
#include <thread>
#include "../port/haze_frame_pacer_settings.h"
#include "../port/haze_display.cpp"
static ULONGLONG test_time=1000;
static HWND test_focus;
static ULONGLONG preview_clock() { return test_time; }
static HWND preview_focus() { return test_focus; }
#define GetTickCount64 preview_clock
#define GetForegroundWindow preview_focus
#include "../port/haze_graphics.cpp"
#include "../port/haze_graphics_live.cpp"
#undef GetTickCount64
#undef GetForegroundWindow
// The renderer's weapon-layer scale, set with the field of view.
static float near_layer_scale=1.0f;
extern "C" void rsx_live_draw_set_near_layer_scale(float scale) { near_layer_scale=scale; }
// The renderer's pre-init GPU probe: a 16 GB card unless a test changes it.
static unsigned long long probe_budget_mb=16000;
static unsigned probe_calls;
extern "C" int rsx_live_draw_probe_gpu(unsigned long long* budget,char* label,size_t cap) {
    ++probe_calls; *budget=probe_budget_mb<<20;
    if (label && cap) std::snprintf(label,cap,"Test GPU");
    return probe_budget_mb!=0;
}
static void test_memory_policy() {
    using haze_video::memory_fit; using haze_video::estimated_gpu_mb; using haze_video::shadow_size;
    // The measured deck points stay within the rounded-up estimate.
    assert(estimated_gpu_mb(1280,720,2048)>=1299 && estimated_gpu_mb(2560,1440,2048)>=1595);
    assert(estimated_gpu_mb(3840,2160,2048)>=2126 && estimated_gpu_mb(5120,2880,2048)>=2889);
    assert(estimated_gpu_mb(2560,1440,8192)>=2371 && estimated_gpu_mb(2560,1440,8192)<2371*1.1);
    assert(shadow_size("native",1440)==2048 && shadow_size("follow",1440)==4096 && shadow_size("1024",2160)==1024);
    // A large card keeps the desktop size.
    auto fit=memory_fit(3840,2160,100,"native",15209);
    assert(fit.width==3840 && fit.height==2160 && !fit.reduced && fit.fits);
    // A 2 GB card on a 4K desktop steps down to the largest size within 80%.
    fit=memory_fit(3840,2160,100,"native",1800);
    assert(fit.reduced && fit.fits && fit.width==1600 && fit.height==900 && fit.estimate_mb<=1440);
    fit=memory_fit(3840,2160,100,"native",2400);
    assert(fit.reduced && fit.fits && fit.width==2560 && fit.height==1440 && fit.estimate_mb<=1920);
    // An 8K desktop on a 4 GB card.
    fit=memory_fit(7680,4320,100,"native",3500);
    assert(fit.reduced && fit.fits && fit.width==3840 && fit.height==2160);
    // Render scale and shadow size count: 200% of 1440p is 5120x2880.
    fit=memory_fit(2560,1440,200,"native",3500);
    assert(fit.reduced && fit.fits && fit.height==1080 && fit.estimate_mb<=2800);
    fit=memory_fit(2560,1440,100,"8192",3000);
    assert(fit.reduced && fit.fits && fit.height==1080);
    // Nothing fits: the floor is 1280x720, reported as not fitting.
    fit=memory_fit(2560,1440,100,"native",1000);
    assert(fit.reduced && !fit.fits && fit.width==1280 && fit.height==720);
    fit=memory_fit(1280,720,100,"native",1000);
    assert(!fit.reduced && !fit.fits && fit.height==720);
    // Odd desktop shapes keep the 16:9 standard sizes below them.
    // An explicit choice is judged at its own size, before any reduction.
    fit=memory_fit(3840,2160,100,"native",2000);
    assert(!fit.requested_fits && fit.requested_mb==haze_video::estimated_gpu_mb(3840,2160,2048) && fit.fits);
    assert(memory_fit(2560,1440,100,"native",2400).requested_fits);
    fit=memory_fit(3440,1440,100,"native",1800);
    assert(fit.reduced && fit.fits && fit.width==1600 && fit.height==900);
    puts("GPU memory estimate and automatic fallback sizes passed");
}
static bool display_active,display_begin_fail,display_restore_fail,display_partial_fail;
static unsigned display_keeps,display_reverts;
bool haze_display_pending() { return display_active; }
bool haze_display_can_keep() { return display_active && !display_partial_fail && !display_restore_fail; }
bool haze_display_begin(void*,const char*,const char*,const char*,std::string& error) {
    // Real Win32/DXGI calls can synchronously reenter read-only window caption
    // code. It must not deadlock, and a second writer must be refused.
    auto snapshot=haze_graphics_state(); (void)haze_graphics_notice(); std::string nested;
    assert(!haze_graphics_apply(snapshot.configured,true,nested));
    if (display_begin_fail) { error="Injected display failure"; display_active=display_partial_fail; return false; }
    display_active=true; return true;
}
bool haze_display_finish(bool keep,std::string& error) {
    if (!keep && display_restore_fail) { error="Injected restore failure"; return false; }
    if (keep) ++display_keeps; else ++display_reverts;
    display_active=false; return true;
}
static bool backend_fail;
static unsigned commits,cancels;
static haze_video_live active_video,pending_video;
extern "C" int haze_video_prepare(const haze_video_live* s,char* error,unsigned size) {
    if (backend_fail) { snprintf(error,size,"Injected allocation failure"); return 0; }
    pending_video=*s; return 1;
}
extern "C" void haze_video_finish(int commit) {
    if (commit) { active_video=pending_video; ++commits; } else ++cancels;
}
static void clear_options() {
    for (const auto& o:haze_video::options()) _putenv_s(o.environment,"");
}
static void config(const char* text) {
    FILE* f=std::fopen("local/test-graphics.ini","wb"); assert(f);
    std::fputs(text,f); std::fclose(f);
}
int main() {
    _set_error_mode(_OUT_TO_STDERR); _set_abort_behavior(0,_CALL_REPORTFAULT|_WRITE_ABORT_MSG);
    _CrtSetReportMode(_CRT_ASSERT,_CRTDBG_MODE_FILE); _CrtSetReportFile(_CRT_ASSERT,_CRTDBG_FILE_STDERR);
    _CrtSetReportMode(_CRT_ERROR,_CRTDBG_MODE_FILE); _CrtSetReportFile(_CRT_ERROR,_CRTDBG_FILE_STDERR);
    clear_options(); _putenv_s("HAZE_GRAPHICS_CONFIG","local/test-graphics.ini");
    config("\xef\xbb\xbf[graphics]\r\nrender_resolution=1777x997\nanti_aliasing=fxaa\nanisotropic_filtering=16\nshadow_resolution=4096\nmip_lod_bias=-0.5\nsharpening=0.3\nexposure=0.5\nvsync=on\nframe_limit=60\n");
    _putenv_s("RSX_MAX_FPS","0"); assert(haze_graphics_initialize());
    assert(!std::strcmp(std::getenv("RSX_MAX_FPS"),"0"));
    assert(haze_native_pacer_selected(nullptr,std::getenv("RSX_MAX_FPS")));
    assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1777x997"));
    assert(!std::strcmp(std::getenv("RSX_ANISOTROPY"),"16"));
    // Exercise the actual INI -> runtime environment -> pacing selection path.
    clear_options(); config("[graphics]\nframe_limit=60\nvsync=off\n");
    assert(haze_graphics_initialize());
    assert(haze_native_pacer_selected(nullptr,std::getenv("RSX_MAX_FPS")));
    assert(!haze_native_pacer_selected("0",std::getenv("RSX_MAX_FPS")));
    clear_options(); config("[graphics]\nframe_limit=30\nvsync=on\n");
    assert(haze_graphics_initialize());
    assert(!haze_native_pacer_selected(nullptr,std::getenv("RSX_MAX_FPS")));
    const char* bad[]={"[graphics]\nframe_limit=60\nsharpening=nan\n",
        "[graphics]\nframe_limit=60\nframe_limit=30\n", "[unknown]\nframe_limit=60\n",
        "[graphics]\ndraw_distance=100\n", "[graphics]\nanti_aliasing=msaa\n",
        "[graphics]\nanisotropic_filtering=3\n", "[graphics]\nshadow_resolution=4095\n",
        "[graphics]\nrender_resolution=8193x720\n", "[graphics]\nexposure=inf\n",
        "[graphics]\nframe_limit=-1\n", "[graphics]\nmip_lod_bias=3\n",
        "[graphics]\ndisplay_mode=exclusive\n", "[graphics]\nwindow_size=native\n",
        "[graphics]\nmonitor=0\n", "[graphics]\nmonitor=1.5\n",
        "[graphics]\nperformance_overlay=yes\n", "[graphics]\noverlay_position=center\n",
        "[graphics]\ncharacter_detail=high\n", "[graphics]\nfield_of_view=49\n",
        "[graphics]\nfield_of_view=91\n", "[graphics]\nfield_of_view=70.5\n", "[graphics]\nfield_of_view=wide\n"};
    for (auto text:bad) {
        clear_options(); config(text); assert(!haze_graphics_initialize());
        assert(!std::getenv("RSX_MAX_FPS")); // Failed file never partially applies.
    }
    clear_options(); config("[graphics]\nframe_limit=60\n");
    _putenv_s("RSX_SHARPENING","2"); assert(!haze_graphics_initialize());
    assert(!std::getenv("RSX_MAX_FPS"));
    haze_display_defaults detected{}; assert(haze_display_detect("primary",detected));
    auto dimensions=[](unsigned w,unsigned h) { return std::to_string(w)+"x"+std::to_string(h); };
    auto check_defaults=[&](const char* monitor="primary") {
        assert(std::getenv("RSX_RENDER_RESOLUTION")==dimensions(detected.render_width,detected.render_height));
        assert(std::getenv("RSX_WINDOW_SIZE")==dimensions(detected.window_width,detected.window_height));
        assert(!std::strcmp(std::getenv("RSX_SHADOW_RESOLUTION"),"native"));
        assert(!std::strcmp(std::getenv("RSX_WINDOW_MODE"),"borderless"));
        for (const auto& o:haze_video::options())
            if(!automatic_size(o)) assert(!std::strcmp(std::getenv(o.environment),!std::strcmp(o.key,"monitor") ? monitor : fallback(o)));
    };
    test_memory_policy();
    clear_options(); config("[graphics]\n"); assert(haze_graphics_initialize()); check_defaults();
    {
        // Automatic render resolution follows the budget; explicit ones don't.
        const unsigned calls=probe_calls;
        auto expected=[&](unsigned scale,unsigned budget) {
            const auto f=haze_video::memory_fit(detected.render_width,detected.render_height,scale,"native",budget);
            return dimensions((f.width*scale+50)/100,(f.height*scale+50)/100);
        };
        probe_budget_mb=1000; clear_options(); config("[graphics]\n"); assert(haze_graphics_initialize());
        assert(probe_calls==calls+1 && std::getenv("RSX_RENDER_RESOLUTION")==expected(100,1000));
        assert(detected.render_height<=720 || !std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1280x720"));
        clear_options(); config("[graphics]\nrender_resolution=2560x1440\n"); assert(haze_graphics_initialize());
        assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"2560x1440"));
        clear_options(); config("[graphics]\nrender_resolution=2560x1440\nrender_scale=50\n"); assert(haze_graphics_initialize());
        assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1280x720"));
        // Fallback sizes are chosen before render scale applies.
        clear_options(); config("[graphics]\nrender_scale=50\n"); assert(haze_graphics_initialize());
        assert(std::getenv("RSX_RENDER_RESOLUTION")==expected(50,1000));
        // An unavailable budget leaves the automatic size alone.
        probe_budget_mb=0; clear_options(); config("[graphics]\n"); assert(haze_graphics_initialize()); check_defaults();
        probe_budget_mb=16000;
        puts("Automatic render resolution memory fallback and explicit-choice preservation passed");
    }
    clear_options(); config("[graphics]\nrender_resolution=auto\nwindow_size=auto\nmonitor=1\n");
    assert(haze_display_detect("1",detected)); assert(haze_graphics_initialize()); check_defaults("1");
    // Automatic rendering is the largest 16:9 size within the desktop.
    assert(detected.render_width && detected.render_height);
    assert(uint64_t(detected.render_width)*9 <= uint64_t(detected.render_height)*16+16 &&
           uint64_t(detected.render_height)*16 <= uint64_t(detected.render_width)*9+9);
    clear_options(); config("[graphics]\nrender_resolution=auto\nwindow_size=auto\n");
    _putenv_s("RSX_RENDER_RESOLUTION","1920x1080"); _putenv_s("RSX_WINDOW_SIZE","960x540");
    assert(haze_graphics_initialize());
    assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1920x1080"));
    assert(!std::strcmp(std::getenv("RSX_WINDOW_SIZE"),"960x540"));
    clear_options(); config("[graphics]\nrender_resolution=native\nwindow_size=800x450\n");
    _putenv_s("RSX_RENDER_RESOLUTION","auto"); _putenv_s("RSX_WINDOW_SIZE","auto");
    assert(haze_display_detect("primary",detected)); assert(haze_graphics_initialize()); check_defaults();
    clear_options(); config("[graphics]\nrender_resolution=automatic\n"); assert(!haze_graphics_initialize());
    // Render scale multiplies the resolved render resolution, rounding each axis.
    clear_options(); config("[graphics]\nrender_resolution=1920x1080\nrender_scale=50\n");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"960x540"));
    clear_options(); config("[graphics]\nrender_resolution=native\nrender_scale=150\n");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1920x1080"));
    clear_options(); config("[graphics]\nrender_resolution=2560x1440\nrender_scale=67\n");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"1715x965"));
    clear_options(); config("[graphics]\nrender_resolution=6000x3000\nrender_scale=200\n");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"8192x6000"));
    clear_options(); config("[graphics]\nrender_resolution=native\nrender_scale=100\n");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"native"));
    clear_options(); config("[graphics]\nrender_resolution=auto\nrender_scale=75\n");
    assert(haze_display_detect("primary",detected)); assert(haze_graphics_initialize());
    { char expected[32]; snprintf(expected,sizeof expected,"%ux%u",(detected.render_width*75+50)/100,(detected.render_height*75+50)/100);
      assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),expected)); }
    // A launcher's explicit render size is scaled too, and the scale itself can be overridden.
    clear_options(); config("[graphics]\nrender_scale=50\n"); _putenv_s("RSX_RENDER_RESOLUTION","1000x500");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"500x250"));
    clear_options(); config("[graphics]\nrender_resolution=1000x500\nrender_scale=50\n"); _putenv_s("HAZE_RENDER_SCALE","200");
    assert(haze_graphics_initialize()); assert(!std::strcmp(std::getenv("RSX_RENDER_RESOLUTION"),"2000x1000"));
    for (const char* bad:{"49","201","75%","0","075x","1000","-50"}) {
        assert(!haze_video::render_scale_percent(bad));
        const std::string text=std::string("[graphics]\nrender_scale=")+bad+"\n";
        clear_options(); config(text.c_str()); assert(!haze_graphics_initialize());
    }
    assert(!haze_video::render_scale_percent(""));
    assert(haze_video::render_scale_percent("050")==50 && haze_video::restart_required("render_scale"));
    // Field of view: original or whole vertical degrees 50..90; startup applies it.
    {
        unsigned degrees=1;
        assert(haze_field_of_view_parse("original",degrees) && degrees==0);
        assert(haze_field_of_view_parse("50",degrees) && degrees==50 && haze_field_of_view_parse("90",degrees) && degrees==90);
        for (const char* bad:{"","49","91","070","7O","-60","60.0","Original"}) assert(!haze_field_of_view_parse(bad,degrees));
        assert(!haze_video::restart_required("field_of_view") && haze_video::defaults().at("field_of_view")=="original");
        clear_options(); config("[graphics]\nfield_of_view=80\n"); assert(haze_graphics_initialize());
        assert(haze_live_field_of_view==80);
        assert(near_layer_scale>1.453f && near_layer_scale<1.454f); // tan 40 / tan 30
        clear_options(); config("[graphics]\nframe_limit=30\n"); assert(haze_graphics_initialize());
        assert(haze_live_field_of_view==0 && near_layer_scale==1.0f);
        clear_options(); // The next checks expect no applied settings.
    }
    assert(!std::getenv("RSX_MAX_FPS"));
    clear_options(); config("[graphics]\nmonitor=16\n");
    haze_display_defaults unused{};
    if(!haze_display_detect("16",unused)) {
        assert(!haze_graphics_initialize()); assert(!std::getenv("RSX_MAX_FPS"));
    }
    // An absent optional config uses the same defaults as an empty INI.
    clear_options(); _putenv_s("HAZE_GRAPHICS_CONFIG","");
    char cwd[MAX_PATH]; assert(GetCurrentDirectoryA(sizeof(cwd),cwd));
    assert(SetCurrentDirectoryA("local")); assert(haze_graphics_initialize()); check_defaults();
    assert(!haze_native_pacer_selected(nullptr,std::getenv("RSX_MAX_FPS")));
    assert(SetCurrentDirectoryA(cwd));
    clear_options(); _putenv_s("HAZE_GRAPHICS_CONFIG","local/nonexistent-graphics.ini");
    assert(!haze_graphics_initialize());
    clear_options(); _putenv_s("HAZE_GRAPHICS_CONFIG","local/test-graphics.ini");
    config("[graphics]\nframe_limit=30\n");
    _putenv_s("RSX_EXPOSURE","0.25"); assert(haze_graphics_initialize());
    auto before=haze_graphics_state();
    assert(before.configured.at("performance_overlay")=="off");
    for (const auto* mode:{"compact","expanded","off"}) {
        haze_graphics_request_overlay_cycle(); haze_graphics_update();
        assert(haze_graphics_state().effective.at("performance_overlay")==mode);
        std::ifstream saved("local/test-graphics.ini"); haze_video::Values readback; std::string detail;
        assert(haze_video::parse(saved,readback,detail) && readback.at("performance_overlay")==mode);
    }
    // Character detail defaults to the full LOD mask and applies live.
    assert(before.configured.at("character_detail")=="full" && haze_live_character_full_detail);
    {
        auto original=before.configured; original["character_detail"]="original"; std::string detail;
        assert(haze_graphics_apply(original,false,detail) && !haze_live_character_full_detail);
        assert(haze_graphics_state().restart.empty());
        assert(haze_graphics_apply(before.configured,false,detail) && haze_live_character_full_detail);
        clear_options(); config("[graphics]\ncharacter_detail=original\n");
        assert(haze_graphics_initialize() && !haze_live_character_full_detail);
        assert(!std::strcmp(std::getenv("HAZE_CHARACTER_DETAIL"),"original"));
        clear_options(); config("[graphics]\ncharacter_detail=original\n"); _putenv_s("HAZE_CHARACTER_DETAIL","full");
        assert(haze_graphics_initialize() && haze_live_character_full_detail);
        assert(haze_graphics_state().overrides.at("character_detail")=="full");
        clear_options(); _putenv_s("RSX_EXPOSURE","0.25"); config("[graphics]\nframe_limit=30\n");
        assert(haze_graphics_initialize());
    }
    auto overlay=before.configured; overlay["performance_overlay"]="expanded"; overlay["overlay_position"]="bottom-right";
    std::string overlay_error;
    assert(haze_graphics_apply(overlay,true,overlay_error));
    assert(active_video.overlay==2 && active_video.overlay_position==3 && haze_graphics_state().restart.empty());
    clear_options(); assert(haze_graphics_initialize());
    assert(haze_graphics_state().effective.at("performance_overlay")=="expanded");
    assert(haze_graphics_state().effective.at("overlay_position")=="bottom-right");
    clear_options(); _putenv_s("RSX_EXPOSURE","0.25"); config("[graphics]\nframe_limit=30\n");
    assert(haze_graphics_initialize());
    backend_fail=true;
    haze_graphics_request_overlay_cycle(); haze_graphics_update();
    assert(haze_graphics_state().effective.at("performance_overlay")=="off");
    backend_fail=false;
    assert(before.overrides.size()==1 && before.overrides.at("exposure")=="0.25");
    std::string error;
    for (int iteration=0;iteration<3;++iteration) for (const auto* quality:{"Low","Medium","High"}) {
        auto requested=before.configured; assert(haze_video::preset(requested,quality));
        requested["frame_limit"]="60"; requested["exposure"]="1"; requested["field_of_view"]="75";
        assert(haze_graphics_apply(requested,true,error));
        assert(haze_live_field_of_view==75 && near_layer_scale>1.0f); // Applies live; no restart.
        auto current=haze_graphics_state();
        assert(current.configured==requested && current.effective.at("exposure")=="0.25");
        assert(current.effective.at("frame_limit")=="60" && haze_live_frame_limit==60);
        assert(active_video.exposure==.25f && active_video.frame_limit==60);
        assert(haze_video::preset_name(current.configured)==quality);
        std::ifstream saved("local/test-graphics.ini"); haze_video::Values loaded;
        assert(haze_video::parse(saved,loaded,error) && loaded==requested);
        saved.close();
        assert(haze_video::preset_name(loaded)==quality);
        assert(haze_graphics_apply(before.configured,true,error));
        assert(haze_graphics_state().restart.empty()); // Restore auto/native startup values.
    }
    auto unchanged=haze_graphics_state(); unsigned count=commits;
    std::string old_file; assert(read_text(unchanged.path,old_file));
    auto rejected=unchanged.configured; rejected["exposure"]="nan";
    assert(!haze_graphics_apply(rejected,true,error) && commits==count);
    rejected=unchanged.configured; rejected.erase("vsync");
    assert(!haze_graphics_apply(rejected,true,error) && commits==count);
    backend_fail=true; rejected=unchanged.configured; haze_video::preset(rejected,"High");
    assert(!haze_graphics_apply(rejected,true,error) && commits==count);
    std::string after_file; assert(read_text(unchanged.path,after_file) && after_file==old_file);
    backend_fail=false;
    // An external editor's later change must survive a stale menu's Apply.
    config("[graphics]\nframe_limit=24\n");
    assert(!haze_graphics_apply(rejected,true,error) && commits==count && cancels==1);
    assert(haze_graphics_state().configured==unchanged.configured);
    haze_graphics_request_reload(); haze_graphics_update();
    assert(haze_graphics_state().effective.at("frame_limit")=="24");
    assert(haze_graphics_state().overrides.size()==1); // Own startup env writes are not overrides.
    const auto now=haze_graphics_state();
    // A locked destination exercises failure after renderer preparation.
    HANDLE locked=CreateFileA(now.path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
    assert(locked!=INVALID_HANDLE_VALUE);
    assert(!haze_graphics_apply(rejected,true,error) && cancels==2);
    CloseHandle(locked);
    assert(haze_graphics_state().configured==now.configured);
    auto custom=now.configured; haze_video::preset(custom,"High"); custom["sharpening"]="0.150";
    assert(haze_video::preset_name(custom)=="High"); custom["sharpening"]="0.2";
    assert(haze_video::preset_name(custom)=="Custom");
    // Timed display transaction uses the actual settings persistence code;
    // window/DXGI and the clock are injected separately from the state machine.
    HWND window=CreateWindowExW(0,L"STATIC",L"Graphics preview owner",WS_OVERLAPPEDWINDOW,0,0,640,480,nullptr,nullptr,GetModuleHandleW(nullptr),nullptr);
    assert(window); test_focus=window;
    const auto baseline=haze_graphics_state();
    std::string baseline_file; assert(read_text(baseline.path,baseline_file));
    auto staged=baseline.configured; staged["display_mode"]="windowed"; staged["window_size"]="960x540"; staged["frame_limit"]="60";
    auto start_preview=[&] {
        assert(haze_graphics_preview(window,staged,true,error));
        const auto p=haze_graphics_state(); assert(p.display_preview && p.display_seconds==15 && !p.display_restore_failed);
        assert(p.configured==baseline.configured && p.effective.at("window_size")=="960x540" && p.effective.at("frame_limit")==baseline.effective.at("frame_limit"));
        std::string text; assert(read_text(baseline.path,text) && text==baseline_file); return p.display_preview;
    };
    unsigned revision=start_preview();
    assert(!haze_graphics_preview(window,staged,true,error));
    assert(!haze_graphics_apply(staged,true,error));
    assert(!haze_graphics_confirm(revision+1,true,error) && display_active);
    haze_graphics_request_reload(); haze_graphics_update(); assert(haze_graphics_state().display_preview==revision);
    test_time+=14999; haze_graphics_update(); assert(haze_graphics_state().display_seconds==1);
    ++test_time; haze_graphics_update(); assert(!haze_graphics_state().display_preview && !display_active);
    assert(haze_graphics_state().effective==baseline.effective);
    revision=start_preview(); test_time+=15000;
    assert(!haze_graphics_confirm(revision,true,error) && !display_active); // Keep exactly at deadline loses
    revision=start_preview(); test_focus=nullptr; haze_graphics_update(); assert(!display_active); test_focus=window;
    revision=start_preview(); test_focus=nullptr;
    assert(!haze_graphics_confirm(revision,true,error) && !display_active); test_focus=window;
    revision=start_preview(); assert(haze_graphics_confirm(revision,false,error) && !display_active);
    revision=start_preview();
    bool wrong_thread_accepted=true;
    std::thread wrong_thread([&] { std::string detail; wrong_thread_accepted=haze_graphics_confirm(revision,true,detail); }); wrong_thread.join();
    assert(!wrong_thread_accepted && display_active);
    locked=CreateFileA(baseline.path.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr); assert(locked!=INVALID_HANDLE_VALUE);
    assert(!haze_graphics_confirm(revision,true,error) && !display_active); CloseHandle(locked);
    assert(haze_graphics_state().configured==baseline.configured && haze_graphics_state().effective==baseline.effective);
    revision=start_preview(); config("[graphics]\nframe_limit=25\n");
    assert(!haze_graphics_confirm(revision,true,error) && !display_active);
    std::string changed_file; assert(read_text(baseline.path,changed_file) && changed_file.find("25")!=std::string::npos);
    config(baseline_file.c_str());
    revision=start_preview(); backend_fail=true;
    assert(!haze_graphics_confirm(revision,true,error) && !display_active); backend_fail=false;
    revision=start_preview(); display_restore_fail=true;
    assert(!haze_graphics_confirm(revision,false,error));
    assert(haze_graphics_state().display_restore_failed && haze_graphics_state().display_preview==revision);
    assert(!haze_graphics_confirm(revision,true,error));
    display_restore_fail=false; assert(haze_graphics_confirm(revision,false,error));
    display_begin_fail=true;
    assert(!haze_graphics_preview(window,staged,true,error) && !haze_graphics_state().display_preview);
    display_partial_fail=true;
    assert(!haze_graphics_preview(window,staged,true,error));
    revision=haze_graphics_state().display_preview; assert(revision && haze_graphics_state().display_restore_failed);
    assert(!haze_graphics_confirm(revision,true,error));
    display_begin_fail=display_partial_fail=false; assert(haze_graphics_confirm(revision,false,error));
    revision=start_preview(); const unsigned kept_before=display_keeps;
    assert(haze_graphics_confirm(revision,true,error) && display_keeps==kept_before+1 && !display_active);
    const auto committed=haze_graphics_state();
    assert(!committed.display_preview && committed.configured==staged && committed.effective.at("window_size")=="960x540" && committed.effective.at("frame_limit")=="60");
    assert(std::find(committed.restart.begin(),committed.restart.end(),"display_mode")==committed.restart.end());
    assert(read_text(baseline.path,changed_file) && changed_file==haze_video::serialize(staged));
    assert(!haze_graphics_confirm(revision,false,error)); // old callback cannot undo a committed change
    auto quality_only=staged; quality_only["frame_limit"]="30";
    assert(haze_graphics_preview(window,quality_only,true,error) && !haze_graphics_state().display_preview);
    // An explicit launch override persists the requested preference but does
    // not preview a display mode that cannot become effective this session.
    clear_options(); config("[graphics]\n"); _putenv_s("RSX_WINDOW_MODE","windowed"); assert(haze_graphics_initialize());
    auto overridden=haze_graphics_state().configured; overridden["display_mode"]="fullscreen";
    assert(haze_graphics_preview(window,overridden,true,error));
    assert(!haze_graphics_state().display_preview && haze_graphics_state().configured.at("display_mode")=="fullscreen" && haze_graphics_state().effective.at("display_mode")=="windowed");
    DestroyWindow(window); std::remove("local/test-graphics.ini");
    std::puts("Graphics configuration: INI, automatic monitor defaults, missing optional file, overrides, BOM/CRLF and atomic rejection passed.");
}
