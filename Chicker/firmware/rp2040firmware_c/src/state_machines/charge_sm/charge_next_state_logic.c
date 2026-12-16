/* NEW ========================== */
// NEXT STATE LOGIC of the charge machine: which state comes next, and nothing else.
// What each state outputs is in charge_output_logic.c.
//
// Functions:
//   1. charge_next_state_logic: the next state, or NO_STATE_CHANGE to stay in this one
//   2. next_state_from_any_state: the ANY STATE boxes
//   3. next_state_from_current_state: switch (state), one case per chart state
//   4. is_fault_state: the fault states nothing may pull the machine out of
#include "charge_sm.h"
#include "../sm_base.h"

// Code-only, page 5 Open 7: nothing may pull the machine out of these, or a fault would not end in Disabled
static bool is_fault_state(ChargeState state)
{
    /* CHANGED: FAULT_NOT_GRANTED added */
    return state == FAULT_OVERVOLTAGE || state == FAULT_UVLO_THERMAL || state == FAULT_TOO_SLOW
           || state == SAFE_CHARGE_TEST_DONE || state == FAULT_NOT_GRANTED;
    /* END ========================== */
}

// ==================================================================== ANY STATE boxes
// checked first because safety beats everything else
static int next_state_from_any_state(const ChargeSM *charge_sm, const ChargeInputs *inputs)
{
    bool stop_requested = inputs->chg_stop_mode_ctrl == 1;
    bool hold_requested = inputs->battery_ok == 1 && !stop_requested && inputs->chg_hold_mode_ctrl == 1;
    ChargeState state = charge_sm->state;

    // default case: no state change, unless an arrow below is true
    int next_state = NO_STATE_CHANGE;

    if (state == DISABLED) {
        // one-way, only a reboot leaves it
    } else if (is_fault_state(state)) {
        // Code-only (Open 7): on its way to Disabled, even if the battery goes
    } else if (charge_sm->overvolt_readings >= charge_sm->constants->OVERVOLT_SAMPLES) {
        // overcharging the caps is the worst thing that can happen
        next_state = FAULT_OVERVOLTAGE;
    } else if (inputs->battery_ok == 0 && state != WAIT_FOR_BAT) {
        // battery gone
        next_state = WAIT_FOR_BAT;
    } else if (stop_requested && state != WAIT_FOR_BAT && state != INHIBITED) {
        // stop and dump
        next_state = INHIBITED;
    } else if (hold_requested && state != NOT_CHARGING) {
        // stop charging but keep the charge, a kick is coming
        next_state = NOT_CHARGING;
    }

    return next_state;
}

// ==================================================================== each state's own arrows
static int next_state_from_current_state(const ChargeSM *charge_sm, uint32_t now_ms, const ChargeInputs *inputs)
{
    const Constants *constants = charge_sm->constants;

    // default case: no state change, unless an arrow below is true
    int next_state = NO_STATE_CHANGE;

    // "time since last chg" on the chart
    int32_t time_since_last_chg = time_since(now_ms, charge_sm->last_chg_time_ms);
    int32_t time_in_state = time_since(now_ms, charge_sm->state_start_time_ms);

    switch (charge_sm->state) {
        // ---- end state
        case DISABLED:
            // one-way, only a reboot leaves it
            break;

        // ---- faults, each sends its event in its one pass
        case FAULT_OVERVOLTAGE:
            // next pass
            next_state = DISABLED;
            break;

        case FAULT_UVLO_THERMAL:
            // next pass
            next_state = DISABLED;
            break;

        case FAULT_TOO_SLOW:
            // next pass
            next_state = DISABLED;
            break;

        case SAFE_CHARGE_TEST_DONE:
            // next pass
            next_state = DISABLED;
            break;

        /* NEW: Charge not granted fault */
        case FAULT_NOT_GRANTED:
            // next pass
            next_state = DISABLED;
            break;
        /* END ========================== */

        // ---- battery start-up path
        case WAIT_FOR_BAT:
            if (inputs->battery_ok == 1 && inputs->chg_stop_mode_ctrl == 0) {
                next_state = NEW_CHARGE_FROM_BAT;
            }
            break;

        case NEW_CHARGE_FROM_BAT:
            // "Wait for 2s" before charging, a safety feature
            if (time_in_state >= (int32_t)constants->BATT_SETTLE_MS) {
                next_state = CHARGE_TOGGLE_RESET;
            }
            break;

        // ---- mode-machine path
        case INHIBITED:
            if (inputs->battery_ok == 1 && inputs->chg_stop_mode_ctrl == 0) {
                next_state = NOT_CHARGING;
            }
            break;

        case NOT_CHARGING:
            if (inputs->chg_hold_mode_ctrl == 0) {
                next_state = NEW_CHARGE;
            }
            break;

        case NEW_CHARGE:
            // only a rising edge on CHARGE starts a cycle, so hold it low first
            if (time_in_state >= (int32_t)constants->NEW_CHARGE_WAIT_MS) {
                next_state = CHARGE_TOGGLE_RESET;
            }
            break;

        // ---- starting a cycle
        case CHARGE_TOGGLE_RESET:
            // GUARD: 500 ms between cycles
            if (time_since_last_chg >= (int32_t)constants->CHARGE_SPACING_MS) {
                next_state = CHARGE_TOGGLE_WAIT;
            }
            break;

        case CHARGE_TOGGLE_WAIT: {
            /* CHANGED: charge_on from the power stage; the not-granted timeout is new */
            // "time since last chg >= 50 && charge_on == 1": counts from the real CHARGE edge
            bool charge_high_for_50ms = inputs->charge_on == 1
                                        && time_since_last_chg >= (int32_t)constants->CHARGE_START_CHECK_MS;

            // a request the power stage never grants means a stuck flag
            bool charge_never_granted = inputs->charge_on == 0
                                        && time_in_state >= (int32_t)constants->CHARGE_GRANT_TIMEOUT_MS;

            if (charge_high_for_50ms && inputs->done_latched == 1) {
                next_state = CHARGE_STARTED;
            } else if (charge_high_for_50ms && inputs->done_latched == 0) {
                // no edge: UVLO, thermal shutdown, or a broken CHARGE / DONE line
                next_state = FAULT_UVLO_THERMAL;
            } else if (charge_never_granted) {
                next_state = FAULT_NOT_GRANTED;
            }
            /* END ========================== */
            break;
        }

        // ---- has it charged?
        case CHARGE_STARTED:
            if (constants->SAFE_CHARGE) {
                // bench test only: stop early at about 50 V
                if (time_since_last_chg >= (int32_t)constants->SAFE_CHARGE_MS) {
                    next_state = CHARGED_TO_50V;
                }
            } else if (time_since_last_chg >= (int32_t)constants->CHARGE_TIMEOUT_MS) {
                // DONE low by 4500 ms means it reached the target
                if (inputs->done_state == 0) {
                    next_state = ASSUMING_CHARGED;
                } else {
                    next_state = FAULT_TOO_SLOW;
                }
            }
            break;

        case CHARGED_TO_50V:
            // "wait 5s" leaves time to measure the bank before it dumps
            if (time_in_state >= (int32_t)constants->SAFE_CHARGE_WAIT_MS) {
                next_state = SAFE_CHARGE_TEST_DONE;
            }
            break;

        // ---- 5 s top-off
        case ASSUMING_CHARGED:
            // the bank slowly drains, so top it off every 5 s
            if (time_since_last_chg >= (int32_t)constants->TOPOFF_PERIOD_MS) {
                next_state = CHARGE_TOGGLE;
            }
            break;

        case CHARGE_TOGGLE:
            // next pass: CHARGE low for one pass, the LT3750 needs 20 us
            next_state = CHARGE_TOGGLE_WAIT;
            break;

        default:
            // every state has a case above, so never used
            break;
    }

    return next_state;
}

// ==================================================================== called by update_state
int charge_next_state_logic(const ChargeSM *charge_sm, uint32_t now_ms, const ChargeInputs *inputs)
{
    int next_state = next_state_from_any_state(charge_sm, inputs);

    if (next_state == NO_STATE_CHANGE) {
        next_state = next_state_from_current_state(charge_sm, now_ms, inputs);
    }

    return next_state;
}
/* END ========================== */
