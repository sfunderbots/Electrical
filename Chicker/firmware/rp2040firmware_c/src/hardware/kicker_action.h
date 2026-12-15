/* NEW ========================== */
// kicker_action: what the mode machine asks the kicker driver for (chart page 7), as in hardware/kicker.py.
// The driver itself (the PIO program) comes with the hardware layer.
#ifndef KICKER_ACTION_H
#define KICKER_ACTION_H

#include <stdint.h>

typedef enum {
    ACT_NONE = 0,
    ACT_FIRE_PW,      // width_us
    ACT_START_PWM,    // freq_hz, duty_percent, duration_us
    ACT_RENEW_PWM,    // duration_us
    ACT_SET_DUTY,     // duty_percent
    ACT_STOP_PWM,     // ends a hold, a single kick pulse finishes
} KickerActionType;

typedef struct {
    KickerActionType type;
    uint32_t width_us;
    uint32_t freq_hz;
    float duty_percent;
    uint32_t duration_us;
} KickerAction;

#endif
/* END ========================== */
