#include "ppu_recomp.h"
#include "haze_camera.h"
#include "haze_benchmark_clock.h"
#include "haze_input.h"
#include "haze_mouse.h"
#include "haze_menu.h"
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <atomic>
#include <array>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

extern "C" void ppu_register_function(uint64_t,void (*)(ppu_context*));
namespace {
float read_float(uint32_t address) {
    uint32_t bits=vm_read32(address); float value;
    std::memcpy(&value,&bits,sizeof(value)); return value;
}
void write_float(uint32_t address,float value) {
    uint32_t bits; std::memcpy(&bits,&value,sizeof(bits)); vm_write32(address,bits);
}
#ifdef _WIN32
// Diagnostic input for repeatable performance comparisons. Absolute angles
// avoid accumulating yaw drift when the two variants have different pad poll
// and simulation rates. This is used only at the already audited local-player
// mouse boundary; normal launches never read a control file or sample QPC here.
/* BEGIN CAMERA BENCHMARK */
struct CameraBenchmark {
    struct Sample {
        LONGLONG qpc, frequency;
        unsigned token, motor;
        double phase, wanted_yaw, actual_yaw, wanted_pitch, actual_pitch;
    };
    static constexpr size_t capacity=65536;
    const char* path=std::getenv("HAZE_BENCHMARK_CAMERA_FILE");
    HANDLE stop_event=nullptr, reader=nullptr;
    std::atomic<unsigned> requested_token{0};
    SRWLOCK sample_lock=SRWLOCK_INIT;
    std::array<Sample,capacity> samples;
    size_t next=0, retained=0;
    unsigned long long recorded=0;
    bool dumped=false;
    LONGLONG frequency=0, origin=0, sample_qpc=0;
    unsigned token=0, owner=0;
    double anchor_yaw=0, anchor_pitch=0, wanted_yaw=0, wanted_pitch=0;
    bool failed=false;
    static DWORD WINAPI read_control(void* opaque) {
        auto* self=static_cast<CameraBenchmark*>(opaque);
        do {
            if (FILE* file=std::fopen(self->path,"r")) {
                unsigned value;
                if (std::fscanf(file,"%u",&value)==1 && value<=1000000)
                    self->requested_token.store(value,std::memory_order_release);
                std::fclose(file);
            }
        } while (WaitForSingleObject(self->stop_event,100)==WAIT_TIMEOUT);
        return 0;
    }
    void stop_reader() {
        if (stop_event) SetEvent(stop_event);
        if (reader) {
            WaitForSingleObject(reader,INFINITE);
            CloseHandle(reader); reader=nullptr;
        }
        if (stop_event) { CloseHandle(stop_event); stop_event=nullptr; }
    }
    ~CameraBenchmark() { stop_reader(); }
    bool apply(uint32_t motor) {
        if (!path || !*path || failed) return false;
        LARGE_INTEGER clock;
        if (!frequency) {
            if (!QueryPerformanceFrequency(&clock) || clock.QuadPart<=0) { failed=true; return false; }
            frequency=clock.QuadPart;
            stop_event=CreateEventW(nullptr,TRUE,FALSE,nullptr);
            if (stop_event) reader=CreateThread(nullptr,0,read_control,this,0,nullptr);
            if (!reader) { failed=true; return false; }
        }
        QueryPerformanceCounter(&clock); sample_qpc=clock.QuadPart;
        unsigned requested=requested_token.load(std::memory_order_acquire);
        // A benchmark timeline schedules the sweep in gameplay frames instead.
        double timeline_seconds=0;
        const bool timeline=haze_benchmark_clock_sweep(requested,timeline_seconds);
        if (requested!=token) {
            token=requested; origin=sample_qpc;
            std::fprintf(stderr,"[benchmark-camera-mode] token=%u qpc=%lld period_s=4 amplitude_deg=30 axis=%s\n",
                token,sample_qpc,pitch_sweep() ? "pitch" : "yaw");
        }
        if (!token) return false;
        const double yaw=read_float(motor+0xb0), base=read_float(motor+0xb4);
        const double pitch=read_float(motor+0xac);
        const float lower=read_float(motor+0x84), upper=read_float(motor+0x80);
        if (!std::isfinite(yaw) || !std::isfinite(base) || !std::isfinite(pitch) ||
            !std::isfinite(lower) || !std::isfinite(upper) || lower>upper ||
            (owner && owner!=motor)) {
            failed=true;
            std::fprintf(stderr,"[benchmark-camera-invalid] motor=%08X owner=%08X qpc=%lld\n",motor,owner,sample_qpc);
            return false;
        }
        if (!owner) {
            owner=motor; anchor_yaw=yaw+base; anchor_pitch=pitch;
            std::fprintf(stderr,"[benchmark-camera-anchor] motor=%08X yaw=%.9f pitch=%.9f qpc=%lld\n",owner,anchor_yaw,anchor_pitch,sample_qpc);
        }
        constexpr double pi=3.14159265358979323846;
        const double seconds=timeline ? timeline_seconds : double(sample_qpc-origin)/frequency;
        // HAZE_BENCHMARK_SWEEP_AXIS=pitch tilts instead of turning, within the
        // game's pitch limits (shadow and depth checks while looking up/down).
        const double swing=(pi/6)*std::sin(seconds*(2*pi/4));
        wanted_yaw=anchor_yaw+(pitch_sweep() ? 0.0 : swing);
        wanted_pitch=std::clamp(anchor_pitch+(pitch_sweep() ? swing : 0.0),double(lower),double(upper));
        write_float(motor+0xb0,static_cast<float>(std::remainder(wanted_yaw-base,2*pi)));
        write_float(motor+0xac,static_cast<float>(wanted_pitch));
        vm_write32(motor+0x14,0); vm_write32(motor+0x18,0);
        vm_write32(motor+0xc8,0); vm_write32(motor+0xcc,0);
        return true;
    }
    static bool pitch_sweep() {
        static const bool pitch=[] {
            const char* axis=std::getenv("HAZE_BENCHMARK_SWEEP_AXIS");
            return axis && !std::strcmp(axis,"pitch");
        }();
        return pitch;
    }
    void audit(uint32_t motor) {
        const Sample sample={
            sample_qpc,frequency,token,motor,double(sample_qpc-origin)/frequency,
            wanted_yaw,double(read_float(motor+0xb0))+read_float(motor+0xb4),
            wanted_pitch,double(read_float(motor+0xac))};
        AcquireSRWLockExclusive(&sample_lock);
        if (!dumped) {
            samples[next]=sample;
            next=(next+1)%capacity;
            if (retained<capacity) ++retained;
            ++recorded;
        }
        ReleaseSRWLockExclusive(&sample_lock);
    }
    void dump() {
        if (!path || !*path) return;
        // Only normal shutdown calls this. The producer never performs audit
        // I/O, waits for the file reader, or takes this lock during file I/O.
        stop_reader();
        AcquireSRWLockExclusive(&sample_lock);
        if (dumped) { ReleaseSRWLockExclusive(&sample_lock); return; }
        dumped=true;
        const size_t count=retained, first=retained<capacity ? 0 : next;
        const auto total=recorded;
        ReleaseSRWLockExclusive(&sample_lock);
        char output[4096];
        const int n=std::snprintf(output,sizeof output,"%s.csv",path);
        FILE* csv=n>0 && static_cast<size_t>(n)<sizeof output ? std::fopen(output,"wb") : nullptr;
        if (!csv) { std::fprintf(stderr,"[benchmark-camera-dump-error] cannot open audit CSV\n"); return; }
        bool error=std::fprintf(csv,"qpc,qpc_frequency,token,motor,phase_s,wanted_yaw,actual_yaw,wanted_pitch,actual_pitch\n")<0;
        for (size_t i=0;i<count;++i) {
            const auto& s=samples[(first+i)%capacity];
            if (std::fprintf(csv,"%lld,%lld,%u,%u,%.9f,%.9f,%.9f,%.9f,%.9f\n",
                s.qpc,s.frequency,s.token,s.motor,s.phase,s.wanted_yaw,s.actual_yaw,s.wanted_pitch,s.actual_pitch)<0)
                error=true;
        }
        if (std::ferror(csv)) error=true;
        if (std::fclose(csv)!=0) error=true;
        std::fprintf(stderr,"[benchmark-camera-dump%s] recorded=%llu retained=%zu overwritten=%llu\n",
            error ? "-error" : "",total,count,total-count);
    }
};
CameraBenchmark& camera_benchmark() { static CameraBenchmark value; return value; }
/* END CAMERA BENCHMARK */
#endif
// Only a player with the local G5 controls component may consume the mouse.
// AI and remote characters share the same updates.
bool local_player(uint32_t actor) {
    const uint32_t controls=actor ? vm_read32(actor+0x1a0) : 0;
    return controls && vm_read32(controls)==0x00dd9f78;
}
// Set by each update of a periscope view. The character's look update runs
// first each frame and must leave the mouse to the view; a count lets it
// resume by itself shortly after the view closes.
unsigned periscope_owns_mouse=0;
void update_look(ppu_context* ctx) {
    static const bool trace=std::getenv("HAZE_MOUSE_TRACE")!=nullptr;
    bool moved=false;
    float before_yaw=0,before_pitch=0;
    double mouse_x=0,mouse_y=0;
    const uint32_t motor=static_cast<uint32_t>(ctx->gpr[3]);
    const uint32_t actor=vm_read32(motor+0x10);
#ifdef _WIN32
    auto& benchmark=camera_benchmark();
    bool benchmark_applied=false;
#endif
    if (local_player(actor)) {
        double x=0,y=0,speed=0; bool invert=false;
        if (periscope_owns_mouse) --periscope_owns_mouse;
        else if (haze_input_take_mouse(x,y,speed,invert) &&
            haze_menu_gameplay_allowed() && vm_read8(motor+0xa0)) {
            const float yaw=read_float(motor+0xb0),pitch=read_float(motor+0xac);
            const float upper=read_float(motor+0x80),lower=read_float(motor+0x84);
            if (std::isfinite(yaw) && std::isfinite(pitch) &&
                std::isfinite(lower) && std::isfinite(upper) && lower<=upper) {
                const auto look=haze_mouse_look(yaw,pitch,x,y,speed,invert,lower,upper);
                moved=x!=0 || y!=0;
                before_yaw=yaw+read_float(motor+0xb4); before_pitch=pitch;
                mouse_x=x; mouse_y=y;
                write_float(motor+0xb0,look.yaw);
                write_float(motor+0xac,look.pitch);
                // Suppress stick input and its angular velocity history. WASD,
                // recoil, animation, collision and camera limits still run.
                vm_write32(motor+0x14,0); vm_write32(motor+0x18,0);
                vm_write32(motor+0xc8,0); vm_write32(motor+0xcc,0);
            }
        }
#ifdef _WIN32
        if (haze_menu_gameplay_allowed() && vm_read8(motor+0xa0)) haze_benchmark_clock_note_gameplay();
        if (benchmark.path && *benchmark.path && haze_menu_gameplay_allowed() && vm_read8(motor+0xa0))
            benchmark_applied=benchmark.apply(motor);
#endif
    }
    func_0024D3A0(ctx);
#ifdef _WIN32
    if (benchmark_applied) benchmark.audit(motor);
#endif
    if (trace && moved)
        std::fprintf(stderr,"[mouse] counts=%.0f,%.0f yaw=%.8f->%.8f pitch=%.8f->%.8f motor=%08X\n",
            mouse_x,mouse_y,before_yaw,read_float(motor+0xb0)+read_float(motor+0xb4),
            before_pitch,read_float(motor+0xac),motor);
}
// The beach mortar and other periscopes leave the character still and aim the
// player's view ("eyes") component instead, through angles of its own that the
// game turns with the stick. This is the motor's virtual view update; add the
// mouse to those angles first, so the game limits them and builds this frame's
// view from them.
void update_view(ppu_context* ctx) {
    static const bool trace=std::getenv("HAZE_MOUSE_TRACE")!=nullptr;
    const uint32_t actor=vm_read32(static_cast<uint32_t>(ctx->gpr[3])+0x10);
    if (local_player(actor)) {
        // A copy keeps the original's arguments, with its stack moved clear.
        ppu_context find=*ctx;
        find.gpr[1]-=0x200;
        find.gpr[3]=actor; find.gpr[4]=actor+0x70; find.gpr[5]=0x65796573; // "eyes"
        func_00455768(&find);
        const uint32_t view=static_cast<uint32_t>(find.gpr[3]);
        // Bits 30 and 29: a fixed viewpoint is in use, and it takes look input.
        constexpr uint32_t periscope=0x60000000;
        double x=0,y=0,speed=0; bool invert=false;
        if (view && (vm_read32(view+0x14)&periscope)==periscope) {
            periscope_owns_mouse=2;
            if (haze_input_take_mouse(x,y,speed,invert) && haze_menu_gameplay_allowed() && (x!=0 || y!=0)) {
                const float yaw=read_float(view+0x44),pitch=read_float(view+0x48);
                if (std::isfinite(yaw) && std::isfinite(pitch)) {
                    const auto look=haze_mouse_periscope(yaw,pitch,x,y,speed,invert,read_float(view+0x148));
                    write_float(view+0x44,look.yaw);
                    write_float(view+0x48,look.pitch);
                    if (trace)
                        std::fprintf(stderr,"[mouse] periscope counts=%.0f,%.0f yaw=%.8f->%.8f pitch=%.8f->%.8f view=%08X\n",
                            x,y,yaw,look.yaw,pitch,look.pitch,view);
                }
            }
        }
    }
    func_0024AB00(ctx);
}
}
void haze_camera_dump_benchmark() {
#ifdef _WIN32
    camera_benchmark().dump();
#endif
}
void haze_camera_initialize() {
    // BLUS30094 01.00: virtual character-look update, BEFORE camera/aim matrices
    // are built. Direct calls to this function are absent in this title's lift.
    // Refuse a different layout instead of writing guessed object offsets.
    if (vm_read32(0x24d3a0)!=0x7d800026 ||
        vm_read32(0x24d3a4)!=0xf821fed1 ||
        vm_read32(0x24dd70)!=0xd09f00ac ||
        vm_read32(0xde0c14)!=0xe499f0 || vm_read32(0xe499f0)!=0x24d3a0) {
        std::fprintf(stderr,"[input] Native mouse camera hook unavailable: unsupported Haze layout\n");
        return;
    }
    ppu_register_function(0x24d3a0,update_look);
    std::fprintf(stderr,"[input] Native mouse camera hook installed (distance-based rotation)\n");
    // The same motor's view update, its only call to the view component, and
    // that component's mode bits and stick-driven angles.
    if (vm_read32(0x24ab00)!=0xf821ff21 || vm_read32(0x24ac94)!=0x48011fcd ||
        vm_read32(0x25cc60)!=0x7c691b78 || vm_read32(0x25d508)!=0xe97f0010 ||
        vm_read32(0x25de60)!=0xd01f0044 || vm_read32(0x25de98)!=0xd01f0048 ||
        vm_read32(0xde0c24)!=0xe49958 || vm_read32(0xe49958)!=0x24ab00) {
        std::fprintf(stderr,"[input] Native mouse periscope hook unavailable: unsupported Haze layout\n");
        return;
    }
    ppu_register_function(0x24ab00,update_view);
}
