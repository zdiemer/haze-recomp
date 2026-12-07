#include "haze_field_of_view.h"
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <string>

extern "C" uint8_t* vm_base;

namespace {
float guest_float(uint32_t address) {
    uint32_t bits; std::memcpy(&bits,vm_base+address,4); bits=_byteswap_ulong(bits);
    float value; std::memcpy(&value,&bits,4); return value;
}
void set_guest_float(uint32_t address,float value) {
    uint32_t bits; std::memcpy(&bits,&value,4); bits=_byteswap_ulong(bits);
    std::memcpy(vm_base+address,&bits,4);
}
}

// Patched guest 00684CB0: the game rebuilds each perspective view's projection
// from its field of view every frame; the culling frustum is derived from the
// same matrix in that function, so geometry and culling widen together.
double haze_field_of_view(uint32_t view,double fov) {
    const unsigned degrees=haze_live_field_of_view.load(std::memory_order_relaxed);
    const double used=double(float(haze_field_of_view_scaled(fov,degrees)));
    // Name each view the first time it is widened, so logs show what the
    // setting reached. Bounded; zoom animations change the angle every frame.
    static std::mutex lock; static uint32_t seen[16]; static unsigned count=0;
    static std::atomic<bool> full{false};
    if (degrees && !full.load(std::memory_order_relaxed)) {
        std::lock_guard<std::mutex> guard(lock);
        bool known=false;
        for (unsigned i=0;i<count && !known;++i) known=seen[i]==view;
        if (!known) {
            seen[count++]=view;
            constexpr double to_degrees=57.29577951308232;
            std::fprintf(stderr,"[fov] view=0x%08X game=%.2f used=%.2f setting=%u\n",view,fov*to_degrees,
                used*to_degrees,degrees);
            if (count==16) full=true;
        }
    }
    return used;
}

// Patched guest 0013E830, just before it draws the visor elements (000CF6F8):
// the current projection is the player's view, pushed beforehand and popped
// afterwards, so scaling it here affects only the visor elements. Anything but
// a perspective matrix (row 2 ending -1, row 3 ending 0) is left alone.
void haze_field_of_view_visor(uint32_t projection) {
    const unsigned degrees=haze_live_field_of_view.load(std::memory_order_relaxed);
    if (!degrees || !projection || !vm_base) return;
    if (guest_float(projection+0x2C)!=-1.0f || guest_float(projection+0x3C)!=0.0f) return;
    const float factor=float(haze_field_of_view_factor(degrees));
    set_guest_float(projection,guest_float(projection)*factor);
    set_guest_float(projection+0x14,guest_float(projection+0x14)*factor);
}
