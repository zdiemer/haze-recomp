// Exercises the guarded job-list delay (0x477258) with stub guest RAM. This is
// a contract test only; it makes no timing or performance claim.
#include "ppu_recomp.h"
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#ifdef _WIN32
#include <windows.h>
#include <io.h>
#endif

void haze_job_list_wait_call(ppu_context*);
bool haze_job_wait_usleep(ppu_context*);
void haze_job_wait_dump_counts(void);

static constexpr uint32_t kToc = 0x00E94EE0u;
static constexpr uint32_t kAnchorEa = kToc - 0x7D6Cu;
static constexpr uint32_t kAnchor = 0x00018000u;
static constexpr uint32_t kTableEa = kAnchor - 0x8000u;
static constexpr uint32_t kTable = 0x00010000u;
static constexpr uint32_t kQueueRootEa = kToc - 0x7C1Cu;
static constexpr uint32_t kQueueRoot = 0x0001A000u;
static constexpr uint32_t kQueueTableEa = kQueueRoot - 0x7FD8u;
static constexpr uint32_t kQueueTable = 0x00014000u;
static constexpr uint32_t kQueueEa = 0x00020000u;
static constexpr uint32_t kQueueBuffer = 0x00030000u;
static constexpr uint32_t kList = 0x00038000u;
static uint8_t guest_memory[0x1000000] = {};
extern "C" uint8_t* vm_base = guest_memory;

static unsigned reads;
static unsigned lock_calls;
static bool lock_held;
static uint32_t rejected_range_address;
static unsigned syscall_duration = 1000;
static bool handled;
static unsigned original_syscalls;

extern "C" int ppu_native_memory_range(uint32_t address, uint32_t size) {
    if (!size || address == rejected_range_address) return 0;
    return address >= 0x10000u && static_cast<uint64_t>(address) + size <= sizeof(guest_memory);
}
extern "C" int ppu_native_memory_available(void) { return 1; }
extern "C" void spu_lockline_lock(void) { assert(!lock_held); lock_held = true; ++lock_calls; }
extern "C" void spu_lockline_unlock(void) { assert(lock_held); lock_held = false; }

static uint32_t be32(uint32_t a) {
    const uint8_t* p = guest_memory + a;
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}
static void set_be32(uint32_t a, uint32_t v) {
    guest_memory[a] = uint8_t(v >> 24); guest_memory[a + 1] = uint8_t(v >> 16);
    guest_memory[a + 2] = uint8_t(v >> 8); guest_memory[a + 3] = uint8_t(v);
}
extern "C" uint32_t vm_read32(uint64_t a) { ++reads; return be32(static_cast<uint32_t>(a)); }
extern "C" uint64_t vm_read64(uint64_t a) {
    ++reads;
    return (uint64_t)be32(static_cast<uint32_t>(a)) << 32 | be32(static_cast<uint32_t>(a) + 4u);
}
extern "C" uint8_t vm_read8(uint64_t) { assert(false && "unexpected guest byte read"); return 0; }

static uint32_t state_ea(uint32_t slot) { return kTable + slot * 0x1450u + 8u; }

void func_0069AD58(ppu_context* ctx) {
    ctx->lr = 0x0068EFF0;
    ctx->gpr[11] = 0x8D;
    ctx->gpr[3] = syscall_duration;
    handled = haze_job_wait_usleep(ctx);
    if (!handled) { ++original_syscalls; ctx->gpr[3] = 0; }
}

// Slots: list of (slot, state, route). A slot of 0xFFFFFFFF is an empty entry.
struct Entry { uint32_t slot; uint8_t state, route; };
template <size_t N>
static void reset(const Entry (&entries)[N]) {
    std::memset(guest_memory, 0, sizeof(guest_memory));
    reads = lock_calls = original_syscalls = 0;
    lock_held = handled = false;
    rejected_range_address = 0;
    syscall_duration = 1000;
    set_be32(kAnchorEa, kAnchor);
    set_be32(kTableEa, kTable);
    set_be32(kQueueRootEa, kQueueRoot);
    set_be32(kQueueTableEa, kQueueTable);
    set_be32(kQueueTable, kQueueEa);
    set_be32(kQueueEa + 0x08u, 16u);
    set_be32(kQueueEa + 0x0Cu, 64u);
    set_be32(kQueueEa + 0x14u, kQueueBuffer);
    set_be32(kQueueEa + 0x1Cu, 1u);
    set_be32(kList + 0x1Cu, static_cast<uint32_t>(N));
    for (size_t i = 0; i < N; ++i) {
        set_be32(kList + 0x30u + uint32_t(i) * 4u, entries[i].slot);
        if (entries[i].slot < 8) {
            guest_memory[state_ea(entries[i].slot)] = entries[i].state;
            guest_memory[state_ea(entries[i].slot) + 1u] = entries[i].route;
        }
    }
}

static ppu_context caller() {
    ppu_context ctx = {};
    ctx.thread_id = 1;
    ctx.gpr[2] = kToc;
    ctx.lr = 0x004772A0;
    ctx.gpr[29] = ctx.gpr[31] = kList;
    return ctx;
}

static uint8_t before[sizeof(guest_memory)];
static void snapshot() { std::memcpy(before, guest_memory, sizeof(guest_memory)); }
static void unchanged() { assert(std::memcmp(before, guest_memory, sizeof(guest_memory)) == 0); }

int main() {
    _putenv_s("HAZE_NATIVE_JOB_WAIT", "");

    // Every listed slot already passes 0x71F6F0 (state 0 or 2); empty entries skipped.
    const Entry done[] = {{1, 2, 0}, {0xFFFFFFFFu, 0, 0}, {3, 0, 2}};
    reset(done); snapshot();
    auto ctx = caller();
    haze_job_list_wait_call(&ctx);
    assert(handled && original_syscalls == 0 && ctx.gpr[3] == 0 && lock_calls == 0);
    unchanged();

    // A pending slot without the queue route keeps waiting until the guest's deadline.
    const Entry pending[] = {{1, 2, 0}, {2, 1, 0}};
    reset(pending); snapshot();
    ctx = caller();
    auto start = std::chrono::steady_clock::now();
    haze_job_list_wait_call(&ctx);
    assert(handled && original_syscalls == 0 && lock_calls == 0);
    assert(std::chrono::steady_clock::now() - start >= std::chrono::microseconds(900));
    unchanged();

    // Another thread completes the slot during the delay.
    reset(pending);
    syscall_duration = 1000;
    ctx = caller();
    std::atomic<bool> go{false};
    std::thread completer([&] {
        while (!go.load()) {}
        const auto until = std::chrono::steady_clock::now() + std::chrono::microseconds(100);
        while (std::chrono::steady_clock::now() < until) {}
        reinterpret_cast<std::atomic<uint8_t>*>(guest_memory + state_ea(2))->store(2);
    });
    go = true;
    haze_job_list_wait_call(&ctx);
    completer.join();
    assert(handled && original_syscalls == 0);

    // A routed pending slot ends the delay once the completion queue has an entry,
    // so the guest can drain it. An empty queue keeps waiting.
    const Entry routed[] = {{4, 1, 2}};
    reset(routed);
    set_be32(kQueueEa + 0x04u, 1u);
    snapshot();
    ctx = caller();
    haze_job_list_wait_call(&ctx);
    assert(handled && lock_calls == 1 && !lock_held);
    unchanged();
    reset(routed); snapshot();
    ctx = caller();
    haze_job_list_wait_call(&ctx);
    assert(handled && lock_calls > 1 && !lock_held);
    unchanged();

    // Exact guard: anything else takes the original syscall without guest reads.
    for (unsigned field = 0; field < 7; ++field) {
        reset(done);
        ctx = caller();
        if (field == 0) ctx.thread_id = 2;
        if (field == 1) ctx.gpr[2]++;
        if (field == 2) ctx.lr = 0x00682574;
        if (field == 3) ctx.gpr[29] += 4;
        if (field == 4) ctx.gpr[29] = ctx.gpr[31] = 0;
        if (field == 5) syscall_duration = 0;
        if (field == 6) syscall_duration = 1001;
        haze_job_list_wait_call(&ctx);
        assert(!handled && original_syscalls == 1 && reads == 0);
    }

    // Invalid lists fall back to the original syscall without writing guest RAM.
    for (unsigned field = 0; field < 4; ++field) {
        reset(done);
        if (field == 0) set_be32(kList + 0x1Cu, 65u);
        if (field == 1) set_be32(kList + 0x30u, 512u);
        if (field == 2) rejected_range_address = state_ea(3);
        if (field == 3) set_be32(kAnchorEa, 0x7000u);
        snapshot();
        ctx = caller();
        haze_job_list_wait_call(&ctx);
        assert(!handled && original_syscalls == 1);
        unchanged();
    }

    // The list scope ends with the call: a bare delay is never handled.
    reset(done);
    ctx = caller();
    ctx.lr = 0x0068EFF0; ctx.gpr[11] = 0x8D; ctx.gpr[3] = 1000;
    assert(!haze_job_wait_usleep(&ctx));

#ifdef _WIN32
    FILE* capture = std::tmpfile();
    assert(capture);
    const int saved = _dup(_fileno(stderr));
    assert(_dup2(_fileno(capture), _fileno(stderr)) == 0);
    haze_job_wait_dump_counts();
    std::fflush(stderr);
    assert(_dup2(saved, _fileno(stderr)) == 0);
    _close(saved);
    std::rewind(capture);
    char line[512] = {};
    unsigned long long native = 0, ready = 0, expired = 0, fallback = 0;
    bool found = false;
    while (std::fgets(line, sizeof(line), capture))
        found |= std::sscanf(line, "[haze-job-list-wait-counts] native=%llu ready=%llu expired=%llu fallback=%llu",
            &native, &ready, &expired, &fallback) == 4;
    std::fclose(capture);
    // The completer case may legitimately expire on a loaded host.
    assert(found && native == 5 && ready >= 2 && ready + expired == 5 && fallback == 4);
#endif
    std::puts("PASS: job-list delay guard, list validation, readiness, queue route and non-mutation");
}
