#include "haze_graphics.h"
#include "haze_display.h"
#include "rsx_graphics_settings.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <fstream>
#include <map>

extern "C" int rsx_live_draw_probe_gpu(unsigned long long* budget,char* label,size_t cap);

namespace {
using haze_video::automatic_size;
using haze_video::fallback;
using haze_video::valid;
std::string allowed(const rsx_graphics_option& option) {
    return std::string(automatic_size(option) ? "auto, or " : "")+option.allowed;
}
}
bool haze_graphics_initialize() {
    const char* configured=std::getenv("HAZE_GRAPHICS_CONFIG");
    const char* path=configured && *configured ? configured : "config/graphics.ini";
    std::ifstream file(path);
    if (!file && configured && *configured) {
        std::fprintf(stderr,"[graphics] Cannot open %s\n",path); return false;
    }
    haze_video::Values values;
    std::string error;
    if (!haze_video::parse(file,values,error)) {
        std::fprintf(stderr,"[graphics] %s: %s\n",path,error.c_str()); return false;
    }
    // Validate the complete file and overrides before changing the process.
    for (const auto& option:haze_video::options()) {
        const char* value=std::getenv(option.environment);
        if (value && *value && !valid(option,value)) {
            std::fprintf(stderr,"[graphics] Invalid %s=%s (expected %s)\n",option.environment,value,allowed(option).c_str()); return false;
        }
    }
    std::map<std::string,std::string> effective,overrides;
    for (const auto& option:haze_video::options()) {
        const char* current=std::getenv(option.environment);
        if (current && *current) overrides[option.key]=current;
        const auto found=values.find(option.key);
        effective[option.key]=current && *current ? current :
            found!=values.end() ? found->second.c_str() : fallback(option);
    }
    const bool automatic_render=effective["render_resolution"]=="auto";
    if(effective["render_resolution"]=="auto" || effective["window_size"]=="auto") {
        haze_display_defaults detected{};
        if(!haze_display_detect(effective["monitor"].c_str(),detected)) return false;
        auto dimensions=[](unsigned w,unsigned h) { return std::to_string(w)+"x"+std::to_string(h); };
        if(effective["render_resolution"]=="auto")
            effective["render_resolution"]=dimensions(detected.render_width,detected.render_height);
        if(effective["window_size"]=="auto")
            effective["window_size"]=dimensions(detected.window_width,detected.window_height);
    }
    // GPU memory: an automatic render resolution steps down to fit the
    // chosen GPU's budget; an explicit one is only reported.
    if (haze_video::render_scale_percent(effective["render_scale"].c_str())) {
        rsx_render_resolution r;
        unsigned long long budget=0; char gpu[160]={};
        const unsigned scale=haze_video::render_scale_percent(effective["render_scale"].c_str());
        if (rsx_render_resolution_parse(&r,1280,720,effective["render_resolution"].c_str())==0) {
            const unsigned budget_mb=rsx_live_draw_probe_gpu(&budget,gpu,sizeof gpu) ? unsigned(budget>>20) : 0;
            const auto fit=haze_video::memory_fit(r.host_w,r.host_h,scale,effective["shadow_resolution"],
                budget_mb ? budget_mb : 1);
            if (!budget_mb) {
                if (automatic_render) std::fprintf(stderr,"[graphics] GPU memory budget unavailable; automatic render resolution %ux%u not checked\n",r.host_w,r.host_h);
            } else if (automatic_render) {
                if (fit.reduced) {
                    std::fprintf(stderr,"[graphics] automatic render resolution %ux%u reduced to %ux%u (estimated %u MB) for the %u MB GPU memory budget on %s\n",
                        r.host_w,r.host_h,fit.width,fit.height,fit.estimate_mb,budget_mb,gpu);
                    effective["render_resolution"]=std::to_string(fit.width)+"x"+std::to_string(fit.height);
                } else std::fprintf(stderr,"[graphics] automatic render resolution %ux%u (estimated %u MB) fits the %u MB GPU memory budget on %s\n",
                        r.host_w,r.host_h,fit.estimate_mb,budget_mb,gpu);
                if (!fit.fits) std::fprintf(stderr,"[graphics] even %ux%u is estimated above four fifths of the budget; lower render scale or shadow resolution if the frame rate drops\n",
                        fit.width,fit.height);
            } else if (!fit.requested_fits) {
                std::fprintf(stderr,"[graphics] render_resolution %s at %u%% is estimated to use %u MB, above four fifths of the %u MB GPU memory budget on %s; lower render resolution, render scale or shadow resolution if the frame rate drops\n",
                    effective["render_resolution"].c_str(),scale,fit.requested_mb,budget_mb,gpu);
            }
        }
    }
    {
        std::string scaled;
        if(!haze_video::scaled_render_resolution(effective["render_resolution"],effective["render_scale"],scaled)) {
            std::fprintf(stderr,"[graphics] Invalid render_resolution=%s with render_scale=%s\n",
                effective["render_resolution"].c_str(),effective["render_scale"].c_str());
            return false;
        }
        if(scaled!=effective["render_resolution"])
            std::fprintf(stderr,"[graphics] render_scale=%s%%: rendering %s at %s\n",effective["render_scale"].c_str(),
                effective["render_resolution"].c_str(),scaled.c_str());
        effective["render_resolution"]=scaled;
    }
    std::fprintf(stderr,"[graphics] %s %s\n",file.is_open() ? "Loaded" : "Defaults; no file at",path);
    for (const auto& option:haze_video::options()) {
        const auto& value=effective.at(option.key);
#ifdef _WIN32
        if (_putenv_s(option.environment,value.c_str())!=0) return false;
#else
        if (setenv(option.environment,value.c_str(),1)!=0) return false;
#endif
        std::fprintf(stderr,"[graphics] %s=%s\n",option.key,value.c_str());
    }
    haze_graphics_started(values,effective,overrides,path);
    return true;
}
