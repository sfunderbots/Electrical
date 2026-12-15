/* NEW ========================== */
// NEXT STATE LOGIC of the mode machine: which state comes next, and nothing else.
// What each state outputs is in mode_output_logic.c.
//
// Functions:
//   1. mode_next_state_logic: the next state, or NO_STATE_CHANGE to stay in this one
//   2. next_state_from_any_state: ANY STATE 1 and 2, with the Which Mode? diamond
//   3. next_state_from_current_state: switch (state), one case per chart state
#include <stddef.h>
#include "mode_sm.h"
#include "../sm_base.h"

// ==================================================================== ANY STATE boxes
// ANY STATE 1 and 2, both except Not Ready. Box 1 first, so a command never beats a fault
static int next_state_from_any_state(const ModeSM *mode_sm, const ModeInputs *inputs)
{
    const Command *command = inputs->command;

    // default case: no state change, unless an arrow below is true
    int next_state = NO_STATE_CHANGE;

    if (mode_sm->state == NOT_READY) {
        // both boxes skip Not Ready
    } else if (inputs->ready == 0) {
        // ANY STATE 1
        next_state = NOT_READY;
    } else if (command != NULL && command->mode != mode_sm->mode) {
        // ANY STATE 2: a different mode; a renew stays, Renew Command already latched it

        // Which Mode? diamond
        if (command->mode == MODE_IDLE) {
            next_state = IDLE_MODE;

        } else if (command->mode == MODE_CHARGE) {
            next_state = CHARGE_MODE;

        } else if (command->mode == MODE_AUTOKICK && mode_sm->damp_active == 0) {
            // Kick Mode Connector; while damp_active it stays, the damp's Wait takes it
            next_state = DE_ARM_KICK;

        } else if (command->mode == MODE_DAMP) {
            // Damp Mode Connector
            next_state = DE_ARM_DAMP;
        }
    }

    return next_state;
}

// ==================================================================== every state
// switch (state): one case per chart state, the sheets in chart order
static int next_state_from_current_state(const ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    const Constants *constants = mode_sm->constants;

    // default case: no state change, unless an arrow below is true
    int next_state = NO_STATE_CHANGE;

    switch (mode_sm->state) {
        // ---------------------------------------------------------------- Mode sheet
        case NOT_READY:
            if (inputs->ready == 1) {
                next_state = IDLE_MODE;
            }
            break;

        case IDLE_MODE:
            // only leaves by ANY STATE 1 or 2
            break;

        case CHARGE_MODE:
            // only leaves by ANY STATE 1 or 2
            break;

        // ---------------------------------------------------------------- Kick sheet
        case DE_ARM_KICK:
            // next pass
            next_state = KICK_READY;
            break;

        case KICK_READY:
            if (mode_sm->new_kick_request == 1) {
                next_state = WAIT_FOR_SPACING;
            }
            break;

        case WAIT_FOR_SPACING:
            // two pulses too close together add up to one oversized kick
            if (inputs->time_since_last_pulse_ms >= constants->KICK_MIN_INTERVAL_MS) {
                next_state = ARM_KICK;
            }
            break;

        case ARM_KICK:
            // next pass
            next_state = WAIT_FOR_KICK;
            break;

        case WAIT_FOR_KICK: {
            int32_t kick_timer = time_since(now_ms, mode_sm->kick_timer_start_ms);

            // the ball is assigned; below 100 V the charger tops up first (also the damp's kick)
            if (inputs->HV_voltage >= constants->KICK_MIN_HV && mode_sm->kick_assigned == 1) {
                next_state = KICK_CHARGE_HOLD;

            } else if (mode_sm->kick_assigned == 0 && kick_timer >= (int32_t)constants->KICK_ARM_TIMEOUT_MS) {
                // only a kick the beam never assigned times out, so never the damp's
                next_state = TIMEOUT;
            }
            break;
        }

        case KICK_CHARGE_HOLD:
            // never kick while the charger is running
            // GUARD: PW already capped to 100-5000 us by Renew Command
            if (inputs->done_state == 0) {
                next_state = KICK_WITH_PW_ASSIGNED;
            }
            break;

        case KICK_WITH_PW_ASSIGNED:
            // next pass
            next_state = DE_ARM_KICK;
            break;

        case TIMEOUT:
            // next pass
            next_state = DE_ARM_KICK;
            break;

        // ---------------------------------------------------------------- Damp sheet
        // ---- starting a damp
        case DE_ARM_DAMP:
            // next pass
            next_state = DAMP_READY;
            break;

        case DAMP_READY:
            // only Damp Ready starts a damp, anywhere else a DAMP is a renew
            if (mode_sm->new_damp_request == 1) {
                next_state = WAIT_FOR_SPACING_AND_HV;
            }
            break;

        case WAIT_FOR_SPACING_AND_HV: {
            // the hold needs a nearly full bank to last
            bool spacing_passed = inputs->time_since_last_pulse_ms >= constants->KICK_MIN_INTERVAL_MS;
            if (spacing_passed && inputs->HV_voltage >= constants->DAMP_MIN_HV) {
                next_state = DAMP_CHARGE_HOLD;
            }
            break;
        }

        case DAMP_CHARGE_HOLD:
            // never kick while the charger is running
            if (inputs->done_state == 0) {
                next_state = INITIAL_KICK;
            }
            break;

        case INITIAL_KICK:
            // next pass
            next_state = WAIT_FOR_SETTLE;
            break;

        case WAIT_FOR_SETTLE: {
            // "5 x PW", counted from the end of the Initial Kick as at RoboCup
            int32_t settle_time_us = (int32_t)(constants->DAMP_SETTLE_PW_MULTIPLE * mode_sm->damp_initial_kick_PW);

            // the last pulse time is when the pulse started, so take the PW off
            int32_t time_since_pulse_end_us = (int32_t)inputs->time_since_last_pulse_us
                                              - (int32_t)mode_sm->damp_initial_kick_PW;
            if (time_since_pulse_end_us >= settle_time_us) {
                next_state = START_DAMPING_PWM;
            }
            break;
        }

        case START_DAMPING_PWM:
            // next pass
            next_state = WAIT;
            break;

        // ---- the damp loop
        // Wait's arrows in numbered order
        case WAIT: {
            int32_t kick_timer = time_since(now_ms, mode_sm->kick_timer_start_ms);
            int32_t damp_timer = time_since(now_ms, mode_sm->damp_timer_start_ms);
            int32_t hv_adjust_timer = time_since(now_ms, mode_sm->hv_adjust_timer_start_ms);

            // (2) waits out the plunger bounce after the Initial Kick
            bool kick_blank_passed = kick_timer >= (int32_t)constants->DAMP_BEAM_BLANK_MS;

            // (3) below 30 V the hold doesn't work, so don't keep pulsing the IGBT
            bool damp_timed_out = damp_timer >= (int32_t)mode_sm->damp_timeout_ms;
            bool bank_drained = inputs->HV_voltage <= constants->DAMP_MIN_HOLD_HV;

            // (1) a repeat DAMP
            if (mode_sm->new_damp_request == 1) {
                next_state = RENEW_DAMP;

            } else if (mode_sm->new_kick_request == 1 && kick_blank_passed) {
                // (2) an AUTOKICK during the damp: the beam can't see the ball while the plunger is out, so let it go
                next_state = STOP_PWM;

            } else if (damp_timed_out || bank_drained) {
                // (3)
                next_state = DAMP_DONE;

            } else if (hv_adjust_timer >= (int32_t)constants->DAMP_ADJUST_PERIOD_MS) {
                // (4) the caps drain while damping, so the duty must rise
                next_state = HV_DUTY_ADJUSTMENT;
            }
            break;
        }

        case RENEW_DAMP:
            // next pass
            next_state = WAIT;
            break;

        case HV_DUTY_ADJUSTMENT:
            // next pass
            next_state = WAIT;
            break;

        // ---- the kick: stop the PWM, then the Kick sheet fires it
        case STOP_PWM:
            // next pass
            next_state = COIL_OFF_WAIT;
            break;

        case COIL_OFF_WAIT:
            // the solenoid current must die down before the fire
            if (inputs->time_since_last_pulse_ms >= constants->DAMP_COIL_OFF_WAIT_MS) {
                // Kick during Damp Connector: skips Kick Ready's 500 ms spacing, new_kick_request is kept
                next_state = WAIT_FOR_KICK;
            }
            break;

        // ---- the damp ends
        case DAMP_DONE:
            // (1) every AUTOKICK ends with EV_KICK_FIRED or EV_ARM_EXPIRED
            if (mode_sm->new_kick_request == 1) {
                next_state = ARM_EXPIRED;

            } else if (mode_sm->new_kick_request == 0) {
                // (2)
                next_state = DE_ARM_DAMP;
            }
            break;

        case ARM_EXPIRED:
            // next pass
            next_state = DE_ARM_DAMP;
            break;

        default:
            // every state has a case above, so never used
            break;
    }

    return next_state;
}

// ==================================================================== called by update_state
int mode_next_state_logic(const ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    int next_state = next_state_from_any_state(mode_sm, inputs);

    if (next_state == NO_STATE_CHANGE) {
        next_state = next_state_from_current_state(mode_sm, now_ms, inputs);
    }

    return next_state;
}
/* END ========================== */
