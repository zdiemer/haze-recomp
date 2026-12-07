#include "../port/haze_frame_pump.h"
#include <cassert>
#include <vector>

static unsigned long long clock_ms;

static bool pending;
static unsigned completed, batch;
static std::vector<unsigned> presented;
static int take_flip() { bool p = pending; pending = false; return p; }
static void present() { presented.push_back(batch); batch = 0; }
static void drain() {
    // Each drain reaches the next completed frame, then stops at its flip.
    batch = ++completed;
    pending = true;
}
static void partial_drain() { batch += 10; } // render pass / wrap / semaphore

int main() {
    haze_drain_frames(drain, take_flip, present);
    assert((presented == std::vector<unsigned>{1}));
    haze_drain_frames(drain, take_flip, present);
    assert((presented == std::vector<unsigned>{1, 2}));
    assert(!pending); // regression: count-only presents left this armed

    // Pending on entry must present before another drain mixes in new work.
    batch = 3; pending = true; completed = 3;
    haze_drain_frames(drain, take_flip, present);
    assert((presented == std::vector<unsigned>{1, 2, 3, 4}));
    assert(!pending);

    // A partially drained frame must keep making progress without presenting.
    haze_drain_frames(partial_drain, take_flip, present);
    haze_drain_frames(partial_drain, take_flip, present);
    assert(presented.size() == 4 && batch == 20);
    pending = true;
    haze_drain_frames(partial_drain, take_flip, present);
    assert(presented.back() == 20 && batch == 10 && !pending);

    // Ticks slower than 16 ms (a present waiting for a 30 FPS limit) must not
    // keep the caller from its message pump: it used to return only at the
    // 240-tick resync, ~8 s later.
    {
        unsigned long long next = 0; clock_ms = 0; int ticks = 0;
        auto now = [] { return clock_ms; };
        auto slow = [&] { ++ticks; clock_ms += 33; };
        int fired = haze_fire_due_ticks(next, now, slow);
        assert(fired == 1 && ticks == 1 && next == 16);
        // Each call fires at most what fits in the budget; behind, but returning.
        for (int i = 0; i < 100; ++i) {
            fired = haze_fire_due_ticks(next, now, slow);
            assert(fired == 1);
        }
        // A backlog over 240 ticks resyncs instead of bursting.
        next = clock_ms - 241 * 16;
        fired = haze_fire_due_ticks(next, now, slow);
        assert(fired == 1 && next == clock_ms - 33 + 16);
    }
    // Fast ticks catch up on everything due, within the budget.
    {
        unsigned long long next = 0; clock_ms = 100; int ticks = 0;
        auto fast = [&] { ++ticks; };
        const int fired = haze_fire_due_ticks(next, [] { return clock_ms; }, fast);
        assert(fired == 7 && ticks == 7 && next == 112);
        assert(haze_fire_due_ticks(next, [] { return clock_ms; }, fast) == 0);
    }
}
