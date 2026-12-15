/* NEW ========================== */
// Shared parts of the state machines, as in rp2040firmware/state_machines/sm_base.py.
//
// Each machine is a C switch (state) { case ...: }, one case per chart box. update_state does it in the usual steps:
//   1. next state logic   picks next_state, NO_STATE_CHANGE means stay
//   2. change state       the only place the state changes
//   3. output logic       sets the outputs from the new state alone, every pass (outputs hold for the whole state)
// One arrow at most per loop pass. The chart's ANY STATE boxes are checked first, so they always win.
#ifndef SM_BASE_H
#define SM_BASE_H

#include <stdint.h>

// next state logic's "stay in this state"
#define NO_STATE_CHANGE (-1)

// Milliseconds (or us) from start_time to now; the subtraction still works when the clock wraps around
static inline int32_t time_since(uint32_t now, uint32_t start_time)
{
    return (int32_t)(now - start_time);
}

// Cap, don't reject: an out-of-range kick or damp still runs, at the nearest limit
static inline uint32_t capped_u32(uint32_t value, uint32_t lowest, uint32_t highest)
{
    uint32_t capped_value = value;
    if (value > highest) {
        capped_value = highest;
    } else if (value < lowest) {
        capped_value = lowest;
    }

    return capped_value;
}

static inline float capped_float(float value, float lowest, float highest)
{
    float capped_value = value;
    if (value > highest) {
        capped_value = highest;
    } else if (value < lowest) {
        capped_value = lowest;
    }

    return capped_value;
}

#endif
/* END ========================== */
