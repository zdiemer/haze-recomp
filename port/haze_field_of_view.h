#pragma once
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
// Video setting field_of_view: "original" keeps the game's camera; a number is
// the vertical field of view, in degrees, that replaces the game's normal 60°
// view (91.5° horizontally at 16:9). Three pieces keep the picture coherent:
// - the patched view update 00684CB0 widens each perspective view's
//   projection, and the culling frustum derived from it
//   (scripts/patches/patch_field_of_view.py);
// - the visor elements (compass, health and nectar bars) are drawn with the
//   view's projection; their draw gets the game's scale back
//   (scripts/patches/patch_field_of_view_visor.py);
// - the held weapon and arms are drawn in the renderer's near depth layer,
//   whose clip x/y the renderer scales back (rsx_near_layer.h), so the weapon
//   keeps the game's look. The visor frame already uses its own projection.
inline constexpr unsigned haze_field_of_view_minimum=50, haze_field_of_view_maximum=90;
// 0 means original.
inline std::atomic<unsigned> haze_live_field_of_view{0};

// "original" -> 0; whole degrees within the range -> degrees; false otherwise.
inline bool haze_field_of_view_parse(const char* value,unsigned& degrees) {
    if (!value) return false;
    if (!std::strcmp(value,"original")) { degrees=0; return true; }
    if (!*value || std::strlen(value)>2) return false;
    unsigned parsed=0;
    for (const char* at=value;*at;++at) {
        if (*at<'0' || *at>'9') return false;
        parsed=parsed*10+unsigned(*at-'0');
    }
    if (parsed<haze_field_of_view_minimum || parsed>haze_field_of_view_maximum) return false;
    degrees=parsed; return true;
}

// How much wider the setting makes every view: the ratio of half-angle
// tangents against the game's 60°. Widening a projection divides its x/y
// terms by this; 1 for original.
inline double haze_field_of_view_factor(unsigned degrees) {
    constexpr double pi=3.14159265358979323846;
    return degrees ? std::tan(degrees*pi/360.0)/std::tan(pi/6.0) : 1.0;
}

// Scale a view's field of view (radians) so the game's 60° view becomes
// `degrees`. The tangent of the half-angle is scaled, so narrower views
// (weapon zoom) keep their magnification relative to the normal view, and
// every projection's x/y terms shrink by the same factor.
inline double haze_field_of_view_scaled(double fov,unsigned degrees) {
    constexpr double pi=3.14159265358979323846;
    if (!degrees || !(fov>0.0) || fov>=pi) return fov;
    return 2.0*std::atan(std::tan(fov*0.5)*haze_field_of_view_factor(degrees));
}

extern "C" void rsx_live_draw_set_near_layer_scale(float scale);
// Apply a parsed setting: the guest hooks read the atomic every frame, and the
// renderer restores the weapon layer by the same factor.
inline void haze_field_of_view_apply(unsigned degrees) {
    haze_live_field_of_view=degrees;
    rsx_live_draw_set_near_layer_scale(float(haze_field_of_view_factor(degrees)));
}

// The patched guest calls this with the view object and the field of view it
// is about to build its projection (and culling frustum) from.
double haze_field_of_view(uint32_t view,double fov);
// The patched visor-element draw calls this with the current projection slot.
void haze_field_of_view_visor(uint32_t projection);
