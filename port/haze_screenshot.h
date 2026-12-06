#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Any thread: capture the next presented frame. Requests made while one is
 * being captured wait for it to finish. */
void haze_screenshot_request(void);
/* Renderer thread: consume a pending request. */
int haze_screenshot_take_request(void);
/* Renderer thread: save a captured frame (tightly packed RGBA rows from
 * malloc). Takes ownership. Encoding and writing happen on a worker thread;
 * at most two frames wait at once, and a third is dropped with a notice. */
void haze_screenshot_save(uint8_t* rgba, uint32_t width, uint32_t height);
/* Renderer TU: a two-line notice drawn over the window for a few seconds,
 * after any capture of that frame. */
void haze_overlay_notice(const char* first, const char* second);
#ifdef __cplusplus
}
#include <string>
#include <windows.h>
/* Pictures\Haze Recomp, or HAZE_SCREENSHOT_DIR when set. */
std::wstring haze_screenshot_directory();
/* "Haze 2026-12-05 20-31-02.png", then " (2)", " (3)"... for later attempts. */
std::wstring haze_screenshot_name(const SYSTEMTIME& time, unsigned attempt);
#endif
