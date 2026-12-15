// Exercise the production camera hook against guest-memory fixtures. The
// original callback observes the values that will build this frame's matrices.
#include <cassert>
#include <cstring>
#include <unordered_map>
#include <cstdio>
#include "../port/haze_camera.cpp"
namespace {
std::unordered_map<uint64_t,uint32_t> memory;
void (*installed)(ppu_context*);
void (*installed_view)(ppu_context*);
double dx,dy;
bool capture=true, inversion=false;
bool gameplay=true;
unsigned original_calls,consumptions;
float observed_yaw,observed_pitch;
constexpr uint32_t motor=0x1000,actor=0x2000,controls=0x3000,view=0x4000;
unsigned view_updates;
bool has_view=true;
}
uint8_t vm_read8(uint64_t a) { return static_cast<uint8_t>(memory[a]); }
uint32_t vm_read32(uint64_t a) { return memory[a]; }
void vm_write32(uint64_t a,uint32_t v) { memory[a]=v; }
extern "C" void ppu_register_function(uint64_t a,void (*fn)(ppu_context*)) {
    if (a==0x24ab00) { installed_view=fn; return; }
    assert(a==0x24d3a0); installed=fn;
}
bool haze_input_take_mouse(double& x,double& y,double& speed,bool& invert) {
    x=dx; y=dy; dx=dy=0; speed=.1; invert=inversion; ++consumptions;
    return capture;
}
bool haze_menu_gameplay_allowed() { return gameplay; }
// No benchmark clock: the camera control token schedules any sweep.
void haze_benchmark_clock_note_gameplay() {}
bool haze_benchmark_clock_sweep(unsigned&,double&) { return false; }
void func_0024D3A0(ppu_context*) {
    ++original_calls;
    observed_yaw=read_float(motor+0xb0); observed_pitch=read_float(motor+0xac);
}
void func_0024AB00(ppu_context* ctx) {
    assert(ctx->gpr[1]==0x9000 && ctx->gpr[3]==motor && ctx->fpr[1]==.016); ++view_updates;
}
void func_00455768(ppu_context* ctx) {
    assert(ctx->gpr[1]<0x9000 && ctx->gpr[3]==actor && ctx->gpr[4]==actor+0x70 && ctx->gpr[5]==0x65796573);
    ctx->gpr[3]=has_view ? view : 0;
}
static bool near_value(double a,double b) { return std::abs(a-b)<1e-5; }
int main() {
    haze_camera_initialize(); assert(!installed); // Fail closed on unknown ELF.
    memory[0x24d3a0]=0x7d800026; memory[0x24d3a4]=0xf821fed1;
    memory[0x24dd70]=0xd09f00ac; memory[0xde0c14]=0xe499f0;
    memory[0xe499f0]=0x24d3a0;
    haze_camera_initialize(); assert(installed && !installed_view); // Each hook checks its own layout.
    memory[0x24ab00]=0xf821ff21; memory[0x24ac94]=0x48011fcd; memory[0x25cc60]=0x7c691b78;
    memory[0x25d508]=0xe97f0010; memory[0x25de60]=0xd01f0044; memory[0x25de98]=0xd01f0048;
    memory[0xde0c24]=0xe49958; memory[0xe49958]=0x24ab00;
    haze_camera_initialize(); assert(installed_view);
    memory[motor+0x10]=actor; memory[actor+0x1a0]=controls;
    memory[controls]=0xdd9f78; memory[motor+0xa0]=1;
    write_float(motor+0x80,1.15f); write_float(motor+0x84,-1.25f);
    ppu_context ctx{}; ctx.gpr[3]=motor;
    auto reset=[] { write_float(motor+0xb0,0); write_float(motor+0xac,0); };
    reset(); dx=1; dy=1; installed(&ctx);
    assert(near_value(observed_yaw,-.00174532925) && near_value(observed_pitch,-.00174532925));
    installed(&ctx); assert(near_value(observed_yaw,-.00174532925)); // No residual motion.
    reset(); dx=900; installed(&ctx); const float fast=observed_yaw;
    assert(near_value(fast,-1.57079632679)); // 90-degree flick in one update, uncapped.
    reset(); for(int i=0;i<90;++i) { dx=10; installed(&ctx); }
    assert(near_value(fast,observed_yaw)); // Distance, regardless of packet/frame count.
    dy=10000; installed(&ctx); assert(near_value(observed_pitch,-1.25));
    inversion=true; dy=10000; installed(&ctx); assert(near_value(observed_pitch,1.15));
    reset(); capture=false; dx=900; installed(&ctx); assert(observed_yaw==0);
    capture=true; memory[controls]=0xdeadbeef; dx=900;
    const auto before=consumptions; installed(&ctx);
    assert(observed_yaw==0 && consumptions==before && dx==900); // AI cannot steal input.
    memory[controls]=0xdd9f78; memory[motor+0xa0]=0; installed(&ctx);
    assert(observed_yaw==0 && dx==0); // Inactive player discards pending counts.
    memory[motor+0xa0]=1; installed(&ctx); assert(observed_yaw==0);
    gameplay=false; dx=900; dy=900; installed(&ctx);
    assert(observed_yaw==0 && observed_pitch==0 && dx==0 && dy==0); // Both axes discarded, even if captured.
    gameplay=true; installed(&ctx); assert(observed_yaw==0 && observed_pitch==0);
    assert(original_calls==101);

    // Periscope views, such as the beach mortar.
    inversion=false; ctx.gpr[1]=0x9000; ctx.gpr[3]=motor; ctx.fpr[1]=.016;
    auto look=[&](double x,double y) { dx=x; dy=y; installed_view(&ctx); };
    auto level=[] { write_float(view+0x44,0); write_float(view+0x48,0); write_float(view+0x148,.8f); };
    auto turned=[](double yaw,double pitch) {
        return near_value(read_float(view+0x44),yaw) && near_value(read_float(view+0x48),pitch);
    };
    level();
    for (uint32_t flags : {0u,0x40000000u,0x20000000u,0x9fffffffu}) { // Not in use, or not taking input.
        memory[view+0x14]=flags; look(100,100); assert(turned(0,0) && dx==100);
    }
    memory[view+0x14]=0xe0000000;
    has_view=false; look(100,100); assert(turned(0,0) && dx==100); has_view=true;
    memory[controls]=0xdeadbeef; look(100,100); assert(turned(0,0) && dx==100); memory[controls]=0xdd9f78;
    // The same angle per count as on foot; this view stores twice its pitch, positive downwards.
    look(100,100); assert(turned(-.174532925,.34906585) && dx==0 && dy==0);
    level(); for (int i=0;i<100;++i) look(1,1);
    assert(std::abs(read_float(view+0x44)+.174532925)<1e-4 && std::abs(read_float(view+0x48)-.34906585)<1e-4);
    level(); inversion=true; look(0,100); assert(turned(0,-.34906585)); inversion=false;
    level(); look(100000,100000); assert(turned(-1.6,1)); look(-1000000,-1000000); assert(turned(1.6,-1));
    level(); write_float(view+0x148,.125f); look(100,0); assert(turned(-.174532925*.15625,0)); // Zoomed in.
    level(); write_float(view+0x148,1); look(100,0); assert(turned(-.174532925,0)); // First frame, before the rate is set.
    // The character leaves the mouse to the view, then takes it back.
    reset(); level(); look(0,0); dx=900;
    installed(&ctx); installed(&ctx); assert(observed_yaw==0 && dx==900);
    installed(&ctx); assert(near_value(observed_yaw,-1.57079632679) && dx==0);
    // Menus and released capture discard motion.
    gameplay=false; look(100,100); assert(turned(0,0) && dx==0); gameplay=true;
    capture=false; look(100,100); assert(turned(0,0) && dx==0); capture=true;
    assert(view_updates==115);
    puts("Native camera: same-frame rotation, no deadzone/cap/drift, distance invariance, limits, gating and periscopes passed.");
}
