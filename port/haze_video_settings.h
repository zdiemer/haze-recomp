#pragma once
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include "rsx_graphics_settings.h"
#include "haze_field_of_view.h"
#include <map>
#include <string>
#include <sstream>
#include <vector>

namespace haze_video {
using Values=std::map<std::string,std::string>;
inline const std::vector<rsx_graphics_option>& options() {
    static const auto result=[] {
        std::vector<rsx_graphics_option> out(std::begin(rsx_graphics_options),std::end(rsx_graphics_options));
        out.push_back({"performance_overlay","HAZE_PERFORMANCE_OVERLAY","off","off, compact or expanded",9,0,0});
        out.push_back({"overlay_position","HAZE_OVERLAY_POSITION","top-left","top-left, top-right, bottom-left or bottom-right",10,0,0});
        out.push_back({"character_detail","HAZE_CHARACTER_DETAIL","full","full or original",11,0,0});
        out.push_back({"render_scale","HAZE_RENDER_SCALE","100","a percentage of the render resolution, 50..200",12,0,0});
        out.push_back({"field_of_view","HAZE_FIELD_OF_VIEW","original","original, or vertical degrees 50..90",13,0,0});
        return out;
    }();
    return result;
}
inline const rsx_graphics_option* find_option(const char* key) {
    for (const auto& o:options()) if (!std::strcmp(o.key,key)) return &o;
    return nullptr;
}
inline std::string trim(std::string text) {
    const auto first=text.find_first_not_of(" \t\r\n");
    return first==std::string::npos ? std::string{} :
        text.substr(first,text.find_last_not_of(" \t\r\n")-first+1);
}
// Strict decimal percentage, 50..200; 0 when invalid.
inline unsigned render_scale_percent(const char* value) {
    if (!value || !*value || std::strlen(value)>3) return 0;
    unsigned percent=0;
    for (const char* at=value;*at;++at) {
        if (*at<'0' || *at>'9') return 0;
        percent=percent*10+unsigned(*at-'0');
    }
    return percent>=50 && percent<=200 ? percent : 0;
}
// Render scale multiplies the resolved render resolution ("native" is the
// game's 1280x720). 100 leaves the value, including "native", unchanged.
inline bool scaled_render_resolution(const std::string& resolution,const std::string& scale,std::string& out) {
    const unsigned percent=render_scale_percent(scale.c_str());
    rsx_render_resolution r;
    if (!percent || rsx_render_resolution_parse(&r,1280,720,resolution.c_str())<0) return false;
    if (percent==100) { out=resolution; return true; }
    auto axis=[&](uint32_t n) {
        const uint64_t scaled=(uint64_t(n)*percent+50)/100;
        return unsigned(scaled<1 ? 1 : scaled>8192 ? 8192 : scaled);
    };
    out=std::to_string(axis(r.host_w))+"x"+std::to_string(axis(r.host_h));
    return true;
}
// GPU memory for automatic render resolution (#20). Peak dedicated use
// measured in the deck scene on 2026-12-06 was linear: about 1.2 GB fixed,
// 115 MB per million render pixels and 12 bytes per shadow-map texel
// (1280x720: 1299 MB, 2560x1440: 1595, 3840x2160: 2126, 5120x2880: 2889;
// 2560x1440 with an 8192 shadow map: 2371). The estimate rounds each up.
inline unsigned shadow_size(const std::string& shadow,unsigned render_height) {
    if (shadow=="native") return 2048;
    if (shadow=="follow") return unsigned((2048ull*render_height+360)/720);
    return unsigned(std::strtoul(shadow.c_str(),nullptr,10));
}
inline unsigned estimated_gpu_mb(unsigned width,unsigned height,unsigned shadow) {
    return unsigned(1200+120.0*width*height/1e6+13.0*double(shadow)*shadow/1e6+.5);
}
// requested_* describe the size asked for, before any reduction.
struct MemoryFit { unsigned width,height,estimate_mb; bool reduced,fits; unsigned requested_mb; bool requested_fits; };
// The automatic render resolution: the detected size, or the largest smaller
// standard 16:9 size whose rendered size (after render scale) is estimated
// to fit four fifths of the budget, leaving room for other programs and for
// scenes heavier than the measured one. Never below 1280x720.
inline MemoryFit memory_fit(unsigned width,unsigned height,unsigned scale_percent,
                            const std::string& shadow,unsigned budget_mb) {
    auto estimate=[&](unsigned w,unsigned h) {
        const unsigned rw=unsigned((uint64_t(w)*scale_percent+50)/100), rh=unsigned((uint64_t(h)*scale_percent+50)/100);
        return estimated_gpu_mb(rw,rh,shadow_size(shadow,rh));
    };
    const uint64_t limit=uint64_t(budget_mb)*4/5;
    MemoryFit fit{width,height,estimate(width,height),false,false,0,false};
    fit.fits=fit.requested_fits=fit.estimate_mb<=limit;
    fit.requested_mb=fit.estimate_mb;
    if (fit.fits || height<=720) return fit;
    for (unsigned h:{2160u,1800u,1440u,1080u,900u,720u}) {
        if (h>=height) continue;
        fit={h*16/9,h,estimate(h*16/9,h),true,false,fit.requested_mb,false};
        fit.fits=fit.estimate_mb<=limit;
        if (fit.fits) break;
    }
    return fit;
}
inline bool automatic_size(const rsx_graphics_option& o) {
    return !std::strcmp(o.key,"render_resolution") || !std::strcmp(o.key,"window_size");
}
inline const char* fallback(const rsx_graphics_option& o) {
    if (!std::strcmp(o.key,"display_mode")) return "borderless";
    if (automatic_size(o)) return "auto";
    if (!std::strcmp(o.key,"shadow_resolution")) return "native";
    return o.fallback;
}
inline bool valid(const rsx_graphics_option& o,const char* value) {
    if (!value) return false;
    if (o.kind==9) return !std::strcmp(value,"off") || !std::strcmp(value,"compact") || !std::strcmp(value,"expanded");
    if (o.kind==10) return !std::strcmp(value,"top-left") || !std::strcmp(value,"top-right") ||
        !std::strcmp(value,"bottom-left") || !std::strcmp(value,"bottom-right");
    if (o.kind==11) return !std::strcmp(value,"full") || !std::strcmp(value,"original");
    if (o.kind==12) return render_scale_percent(value)!=0;
    if (o.kind==13) { unsigned degrees; return haze_field_of_view_parse(value,degrees); }
    return (automatic_size(o) && value && !std::strcmp(value,"auto")) || rsx_graphics_valid(&o,value);
}
inline Values defaults() {
    Values out; for (const auto& o:options()) out[o.key]=fallback(o); return out;
}
inline bool validate(const Values& values,std::string& error) {
    for (const auto& [key,value]:values) {
        const auto* o=find_option(key.c_str());
        if (!o || !valid(*o,value.c_str())) { error="Invalid video setting: "+key+"="+value; return false; }
    }
    return true;
}
inline bool parse(std::istream& file,Values& result,std::string& error) {
    Values read; std::string line,section; unsigned number=0;
    while (std::getline(file,line)) {
        ++number;
        if (number==1 && line.compare(0,3,"\xef\xbb\xbf")==0) line.erase(0,3);
        line=trim(line.substr(0,line.find_first_of(";#")));
        if (line.empty()) continue;
        if (line.front()=='[' && line.back()==']') {
            section=trim(line.substr(1,line.size()-2));
            if (section=="graphics") continue;
            error="Unknown section on line "+std::to_string(number); return false;
        }
        const auto split=line.find('='); const auto key=trim(line.substr(0,split));
        if (section!="graphics" || split==std::string::npos || read.count(key)) {
            error="Invalid or duplicate setting on line "+std::to_string(number); return false;
        }
        read[key]=trim(line.substr(split+1));
    }
    if (file.bad()) { error="Could not read video settings."; return false; }
    if (!validate(read,error)) return false;
    result=defaults(); for (const auto& [key,value]:read) result[key]=value;
    return true;
}
inline bool restart_required(const std::string& key) {
    return key=="display_mode" || key=="monitor" || key=="window_size" ||
        key=="render_resolution" || key=="render_scale" || key=="shadow_resolution" || key=="gpu";
}
// Quality presets leave display, timing and brightness preferences alone.
inline bool preset(Values& values,const std::string& name) {
    if (name!="Low" && name!="Medium" && name!="High") return false;
    values["anti_aliasing"]=name=="Low" ? "off" : "fxaa";
    values["anisotropic_filtering"]=name=="Low" ? "1" : name=="Medium" ? "4" : "16";
    values["shadow_resolution"]=name=="Low" ? "1024" : name=="Medium" ? "native" : "4096";
    values["mip_lod_bias"]="0";
    values["sharpening"]=name=="High" ? "0.15" : "0";
    return true;
}
inline std::string preset_name(const Values& values) {
    for (const auto* name:{"Low","Medium","High"}) {
        Values candidate; preset(candidate,name); bool match=true;
        for (const auto& [key,value]:candidate) {
            const auto found=values.find(key);
            if (found==values.end()) { match=false; break; }
            const auto* o=rsx_graphics_find_option(key.c_str());
            const bool same=o->kind==2 || o->kind==4 ?
                std::strtod(found->second.c_str(),nullptr)==std::strtod(value.c_str(),nullptr) : found->second==value;
            if (!same) { match=false; break; }
        }
        if (match) return name;
    }
    return "Custom";
}
inline std::string serialize(const Values& values) {
    std::ostringstream out; out<<"[graphics]\n";
    for (const auto& o:options()) out<<o.key<<" = "<<values.at(o.key)<<'\n';
    return out.str();
}
}
