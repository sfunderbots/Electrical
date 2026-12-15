/* NEW ========================== */
// The damping duty formula, as in hardware/kicker.py.
#include <math.h>
#include <stddef.h>
#include "damp_duty.h"

float max_duty_for_power(const Constants *constants, float HV_voltage)
{
    float max_duty = constants->DAMP_DUTY_MAX;

    // an empty bank keeps the plain maximum, and avoids dividing by 0
    if (HV_voltage > 0.0f) {
        max_duty = 100.0f * sqrtf(constants->DAMP_MAX_HOLD_POWER_W * constants->DAMP_R_EFF_OHM) / HV_voltage;
    }

    return max_duty;
}

// Duty for the next PWM segment.
// Mode 1 (hold force): D = D0 * V_start / V. Coil current ~ D*V/R and force ~ I^2, so D*V
// constant keeps the force at the tuned value as the bank drains, and never above it.
// Mode 2 reproduces the RoboCup 2026 formula (including its whole-% truncation).
// Mode 0 holds D0. limited = a cap (gain, duty or power) cut the result.
float damp_duty(const Constants *constants, float damp_duty_percent, float start_HV_voltage, float HV_voltage,
                int32_t held_time_ms, bool *limited)
{
    bool was_limited = false;
    float adjusted_duty = damp_duty_percent;

    if (constants->DAMP_COMP_MODE == COMP_HOLD_FORCE) {
        // D * V constant keeps the hold force at the tuned value as the bank drains
        float gain = start_HV_voltage / fmaxf(HV_voltage, 1.0f);
        if (gain > constants->DAMP_COMP_MAX_GAIN) {
            gain = constants->DAMP_COMP_MAX_GAIN;
            was_limited = true;
        }

        adjusted_duty = damp_duty_percent * gain;
    } else if (constants->DAMP_COMP_MODE == COMP_ROBOCUP) {
        // the RoboCup 2026 formula, its whole-% truncation included
        float HV_ratio = constants->DAMP_LEGACY_NOMINAL_V / fmaxf(HV_voltage, constants->DAMP_MIN_V);
        adjusted_duty = (float)(int32_t)(damp_duty_percent * powf(HV_ratio, constants->DAMP_LEGACY_EXP));
        adjusted_duty = fmaxf(damp_duty_percent, adjusted_duty);
    }

    // the catch boost is a kept tuning option, off at RoboCup
    if (constants->DAMP_CATCH_MS > 0 && held_time_ms < (int32_t)constants->DAMP_CATCH_MS) {
        adjusted_duty += constants->DAMP_CATCH_BOOST;
    }

    if (adjusted_duty > constants->DAMP_DUTY_MAX) {
        adjusted_duty = constants->DAMP_DUTY_MAX;
        was_limited = true;
    }

    if (adjusted_duty < constants->DAMP_DUTY_MIN) {
        adjusted_duty = constants->DAMP_DUTY_MIN;
    }

    // applied last, the power limit always wins
    float max_power_duty = max_duty_for_power(constants, HV_voltage);
    if (adjusted_duty > max_power_duty) {
        adjusted_duty = max_power_duty;
        was_limited = true;
    }

    if (limited != NULL) {
        *limited = was_limited;
    }

    return adjusted_duty;
}
/* END ========================== */
