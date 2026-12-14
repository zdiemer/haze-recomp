#pragma once
#include "cellPad.h"
#include <algorithm>
#include <cmath>
#include <cstdint>

// Haze asks for a SIXAXIS shake to put out fire, throw a grenade back and win
// knife struggles. The DS3 reports each axis as a 10-bit word: 512 is zero,
// about 113 counts are one g, and a pad lying flat reads Y=399 from gravity.
// Zero means "no motion source" to the SDK, which then reports rest.
constexpr double haze_sixaxis_counts_per_g=113.0;
inline u16 haze_sixaxis_word(double value) {
    return u16(std::clamp(std::lround(value),1l,1023l));
}
// Bound Shake input: a 5 Hz swing of about 3.5 g on every axis, the motion of a
// pad shaken hard by hand, while the binding is held.
inline void haze_shake(CellPadHostInput& input,uint64_t milliseconds) {
    const double phase=double(milliseconds%200)/200*6.283185307179586;
    const double s=std::sin(phase),c=std::cos(phase);
    input.sensor_x=haze_sixaxis_word(512+400*s);
    input.sensor_y=haze_sixaxis_word(399+300*c);
    input.sensor_z=haze_sixaxis_word(512+400*c);
    input.sensor_g=haze_sixaxis_word(512+300*s);
}
// A controller's own accelerometer (m/s^2, SDL axes: +Y up when flat) and yaw
// rate (rad/s). Flat and still, this reads the DS3's rest values.
inline void haze_motion(CellPadHostInput& input,const float accel[3],const float* gyro) {
    constexpr double gravity=9.80665;
    input.sensor_x=haze_sixaxis_word(512-accel[0]/gravity*haze_sixaxis_counts_per_g);
    input.sensor_y=haze_sixaxis_word(512-accel[1]/gravity*haze_sixaxis_counts_per_g);
    input.sensor_z=haze_sixaxis_word(512-accel[2]/gravity*haze_sixaxis_counts_per_g);
    // The DS3 gyro reports yaw at about 123 counts per 90 degrees a second.
    if (gyro) input.sensor_g=haze_sixaxis_word(512-gyro[1]*57.29577951308232*123/90);
}
