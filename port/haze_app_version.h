#pragma once

// The application version the lift was made from (#240). An executable runs
// one lift, so guest addresses that moved between 01.00 and 01.36 are chosen
// at compile time. port/CMakeLists.txt defines HAZE_APP_0136 for each source
// that includes this header; builds without it, such as the asset-free tests,
// use 01.00.
#if defined(HAZE_APP_0136) && HAZE_APP_0136
#define HAZE_APP_ADDRESS(v0100, v0136) (v0136)
#else
#define HAZE_APP_ADDRESS(v0100, v0136) (v0100)
#endif
