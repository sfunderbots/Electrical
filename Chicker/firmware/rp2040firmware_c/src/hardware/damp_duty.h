/* NEW ========================== */
// The damping duty formula, as in hardware/kicker.py (damp_duty, max_duty_for_power). Pure maths, no hardware.
#ifndef DAMP_DUTY_H
#define DAMP_DUTY_H

#include <stdbool.h>
#include <stdint.h>
#include "../constants.h"

// DAMP_COMP_MODE values
#define COMP_FIXED 0
#define COMP_HOLD_FORCE 1
#define COMP_ROBOCUP 2

// Duty (%) for the next PWM segment. *limited = a cap cut it (may be NULL)
float damp_duty(const Constants *constants, float damp_duty_percent, float start_HV_voltage, float HV_voltage,
                int32_t held_time_ms, bool *limited);

// Largest duty (%) that keeps a hold under DAMP_MAX_HOLD_POWER_W
float max_duty_for_power(const Constants *constants, float HV_voltage);

#endif
/* END ========================== */
