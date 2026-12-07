#pragma once

// A FIFO drain can stop at a completed flip. Consume that notification before
// doing another drain, and also when this drain returns. A count-only present
// leaves the notification armed and presents the same frame again next time.
inline void haze_drain_frames(void (*drain)(), int (*take_flip)(),
                              void (*present)())
{
    if (take_flip()) present();
    drain();
    if (take_flip()) present();
}

// Fires the 16 ms vblank ticks that are due. Each tick can present, and a
// present under a frame limit waits for its slot (33 ms at 30 FPS), so ticks
// can take longer than they advance. Return after budget_ms anyway: the caller
// pumps the window's messages next, and a catch-up run that only ended at the
// 240-tick resync left the window unpumped for ~8 s ("Not Responding", late or
// lost mouse and keyboard input). Ticks still due run on the next call; a
// backlog over 240 ticks resyncs to now. Returns the ticks fired.
template <class Now, class Tick>
inline int haze_fire_due_ticks(unsigned long long& next_tick, Now now_ms, Tick tick,
                               unsigned long long budget_ms = 32)
{
    const unsigned long long start = now_ms();
    if ((long long)(start - next_tick) >= 240LL * 16) next_tick = start;
    int fired = 0;
    while ((long long)(now_ms() - next_tick) >= 0) {
        tick();
        next_tick += 16;
        ++fired;
        if (now_ms() - start >= budget_ms) break;
    }
    return fired;
}
