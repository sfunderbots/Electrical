/* NEW ========================== */
// OUTPUT LOGIC of the mode machine: what each state outputs, and nothing else.
// Which state comes next is in mode_next_state_logic.c.
//
// Functions:
//   1. mode_output_logic: the chart's defaults, then switch (state), one case per chart state
//   2. damp_duration_us: how long the driver may run the PWM on its own
//   3. damp_done_event: EV_DAMP_DONE, sent by Stop PWM and Damp Done
#include <stddef.h>
#include "mode_sm.h"
#include "../sm_base.h"
#include "../../hardware/damp_duty.h"

// The driver runs the PWM this much longer than the damp timeout, so Wait's timeout ends a normal damp
#define PWM_EXTRA_SEGMENTS 2

// stop_pwm does nothing unless the PWM runs, so a kick pulse in flight finishes
static const KickerAction STOP_PWM_ACTION = { .type = ACT_STOP_PWM };

// ==================================================================== used by two states each
// How long the driver may run the PWM on its own (us). Start Damping PWM and Renew Damp
static uint32_t damp_duration_us(const ModeSM *mode_sm)
{
    uint32_t extra_time_ms = PWM_EXTRA_SEGMENTS * mode_sm->constants->DAMP_SEGMENT_MS;
    return (mode_sm->damp_timeout_ms + extra_time_ms) * 1000u;
}

/* CHANGED: HV from before the Initial Kick, was from the PWM start */
// EV_DAMP_DONE: how long the PWM held, HV before the Initial Kick and now. Stop PWM and Damp Done
static Event damp_done_event(const ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    float hv_after_damp = inputs->HV_voltage;

    // voltages are sent in tenths of a volt
    Event damp_done = {
        .code = EV_DAMP_DONE,
        .a = time_since(now_ms, mode_sm->pwm_start_time_ms),
        .b = (int32_t)(mode_sm->hv_before_damp * 10.0f),
        .c = (int32_t)(hv_after_damp * 10.0f),
    };
    return damp_done;
}
/* END ========================== */

// ==================================================================== called by update_state
// Outputs are 0 / none unless the state says otherwise (chart note). armed is set by each state
void mode_output_logic(ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    const Constants *constants = mode_sm->constants;

    // default case: every state starts with these, then changes its own
    mode_sm->chg_stop_mode_ctrl = 0;
    mode_sm->chg_hold_mode_ctrl = 0;
    mode_sm->kicker_action = (KickerAction){ .type = ACT_NONE };
    mode_sm->event = (Event){ .code = EV_NONE };

    switch (mode_sm->state) {
        // ---------------------------------------------------------------- Mode sheet
        // Each stops the damping PWM, which replaces the old Aborts
        case NOT_READY:
            // how the supervisor's stop reaches Charge and the kicker
            mode_sm->armed = 0;
            mode_sm->chg_stop_mode_ctrl = 1;
            mode_sm->kicker_action = STOP_PWM_ACTION;
            mode_sm->mode = MODE_NONE;
            mode_sm->damp_active = 0;
            break;

        case IDLE_MODE:
            mode_sm->armed = 0;
            mode_sm->chg_stop_mode_ctrl = 1;
            mode_sm->kicker_action = STOP_PWM_ACTION;
            mode_sm->mode = MODE_IDLE;
            mode_sm->damp_active = 0;
            break;

        case CHARGE_MODE:
            mode_sm->armed = 0;
            mode_sm->kicker_action = STOP_PWM_ACTION;
            mode_sm->mode = MODE_CHARGE;
            mode_sm->damp_active = 0;
            break;

        // ---------------------------------------------------------------- Kick sheet
        // armed is always written first
        case DE_ARM_KICK:
            // armed first, or the beam interrupt could assign in between
            mode_sm->armed = 0;

            // new_kick_request is kept, so Kick Ready starts it
            mode_sm->kick_assigned = 0;
            mode_sm->mode = MODE_AUTOKICK;
            break;

        case KICK_READY:
            mode_sm->armed = 0;
            break;

        case WAIT_FOR_SPACING:
            mode_sm->armed = 0;
            break;

        case ARM_KICK:
            // the beam may assign from now
            mode_sm->armed = 1;
            break;

        case WAIT_FOR_KICK:
            mode_sm->armed = 1;
            break;

        case KICK_CHARGE_HOLD:
            mode_sm->armed = 1;

            // CHARGE must be low before a pulse
            mode_sm->chg_hold_mode_ctrl = 1;
            break;

        case KICK_WITH_PW_ASSIGNED:
            // armed through the fire, De-arm Kick drops it
            mode_sm->armed = 1;
            mode_sm->chg_hold_mode_ctrl = 1;
            mode_sm->kicker_action = (KickerAction){ .type = ACT_FIRE_PW, .width_us = mode_sm->kick_PW };

            // one AUTOKICK = one kick, an AUTOKICK this pass was only a renew
            mode_sm->new_kick_request = 0;

            /* CHANGED: was EV_KICK_FIRED here, now sent once the bank has drained */
            // the pulse starts later this pass, so this HV is from before it
            mode_sm->hv_before_kick = inputs->HV_voltage;
            mode_sm->kick_fired_pending = 1;
            mode_sm->kick_fire_time_ms = now_ms;
            /* END ========================== */
            break;

        case TIMEOUT:
            mode_sm->armed = 0;

            /* CHANGED: HV in b, armed moved to c */
            // c = 1: it was armed, no ball came
            mode_sm->event = (Event){ .code = EV_ARM_EXPIRED, .a = (int32_t)mode_sm->kick_PW,
                                      .b = (int32_t)(inputs->HV_voltage * 10.0f), .c = 1 };
            /* END ========================== */

            // a late ball must not be kicked
            mode_sm->new_kick_request = 0;
            break;

        // ---------------------------------------------------------------- Damp sheet
        // armed is always written first
        // ---- starting a damp
        case DE_ARM_DAMP:
            // armed first, or the beam interrupt could assign in between
            mode_sm->armed = 0;

            // every damp starts clean; new_damp_request is the DAMP that brought it here
            mode_sm->kick_assigned = 0;
            mode_sm->new_kick_request = 0;
            mode_sm->mode = MODE_DAMP;
            break;

        case DAMP_READY:
            mode_sm->armed = 0;
            break;

        case WAIT_FOR_SPACING_AND_HV:
            mode_sm->armed = 0;

            // the damp is starting, so this DAMP isn't taken again as a renew
            mode_sm->new_damp_request = 0;
            break;

        case DAMP_CHARGE_HOLD:
            mode_sm->armed = 0;

            // CHARGE must be low before a pulse
            mode_sm->chg_hold_mode_ctrl = 1;
            break;

        case INITIAL_KICK:
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;

            // throws the plunger out to meet the ball
            mode_sm->kicker_action = (KickerAction){ .type = ACT_FIRE_PW, .width_us = mode_sm->damp_initial_kick_PW };

            // the damp has started, so an AUTOKICK from here is a real kick
            mode_sm->damp_active = 1;

            /* NEW: EV_DAMP_DONE's start HV now includes the Initial Kick */
            // the pulse starts later this pass, so this HV is from before it
            mode_sm->hv_before_damp = inputs->HV_voltage;
            /* END ========================== */
            break;

        case WAIT_FOR_SETTLE:
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;
            break;

        case START_DAMPING_PWM:
            /* CHANGED: EV_DAMP_DONE's HV now from hv_before_damp */
            // Code-only, not on the chart: start HV for the duty formula, start time for EV_DAMP_DONE
            /* END ========================== */
            mode_sm->pwm_start_HV_voltage = inputs->HV_voltage;
            mode_sm->pwm_start_time_ms = now_ms;

            // duty from the command, corrected for the bank voltage
            mode_sm->adjusted_duty = damp_duty(constants, mode_sm->damp_duty_percent, mode_sm->pwm_start_HV_voltage,
                                               inputs->HV_voltage, 0, NULL);
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;
            mode_sm->kicker_action = (KickerAction){ .type = ACT_START_PWM, .freq_hz = mode_sm->damp_freq,
                                                     .duty_percent = mode_sm->adjusted_duty,
                                                     .duration_us = damp_duration_us(mode_sm) };

            // the wait before the PWM must not use up the timeout
            mode_sm->damp_timer_start_ms = now_ms;
            break;

        // ---- the damp loop
        case WAIT:
            // the plunger is out, so the beam can't see the ball
            mode_sm->armed = 0;

            // the PWM keeps running
            mode_sm->chg_hold_mode_ctrl = 1;
            break;

        case RENEW_DAMP:
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;

            // no new Initial Kick, Renew Command already took the settings and restarted damp_timer
            mode_sm->kicker_action = (KickerAction){ .type = ACT_RENEW_PWM, .duration_us = damp_duration_us(mode_sm) };
            mode_sm->new_damp_request = 0;
            break;

        case HV_DUTY_ADJUSTMENT: {
            int32_t held_time_ms = time_since(now_ms, mode_sm->pwm_start_time_ms);

            // the caps drain while damping, so the duty must rise
            mode_sm->adjusted_duty = damp_duty(constants, mode_sm->damp_duty_percent, mode_sm->pwm_start_HV_voltage,
                                               inputs->HV_voltage, held_time_ms, NULL);
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;

            // the driver uses it from the next 25 ms segment
            mode_sm->kicker_action = (KickerAction){ .type = ACT_SET_DUTY, .duty_percent = mode_sm->adjusted_duty };
            mode_sm->hv_adjust_timer_start_ms = now_ms;
            break;
        }

        // ---- the kick: stop the PWM, then the Kick sheet fires it
        case STOP_PWM:
            // the plunger comes back first, Wait for Kick arms
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;
            mode_sm->kicker_action = STOP_PWM_ACTION;
            mode_sm->event = damp_done_event(mode_sm, now_ms, inputs);

            // the damp is committed to the kick, so AUTOKICK repeats are renews from here
            mode_sm->mode = MODE_AUTOKICK;
            mode_sm->damp_active = 0;
            break;

        case COIL_OFF_WAIT:
            mode_sm->armed = 0;
            mode_sm->chg_hold_mode_ctrl = 1;
            break;

        // ---- the damp ends
        case DAMP_DONE:
            mode_sm->armed = 0;
            mode_sm->kicker_action = STOP_PWM_ACTION;
            mode_sm->event = damp_done_event(mode_sm, now_ms, inputs);
            mode_sm->damp_active = 0;
            break;

        case ARM_EXPIRED:
            mode_sm->armed = 0;

            /* CHANGED: HV in b, armed moved to c */
            // c = 0: asked inside the 100 ms blank, never armed (the Kick sheet's c = 1 is armed, no ball)
            mode_sm->event = (Event){ .code = EV_ARM_EXPIRED, .a = (int32_t)mode_sm->kick_PW,
                                      .b = (int32_t)(inputs->HV_voltage * 10.0f), .c = 0 };
            /* END ========================== */
            break;

        default:
            // every state has a case above, so never used
            break;
    }

    /* NEW: Kick sheet's EVERY PASS box, after the state so a state's event goes first */
    // ---------------------------------------------------------------- EVERY PASS (any state, not a state)
    // the pulse has ended and the HV settled; the charger can't restart for NEW_CHARGE_WAIT_MS
    // kick_fire_time, not the driver's pulse time: that is still the last pulse in the fire pass
    uint32_t kick_drain_time_ms = mode_sm->kick_PW / 1000u + constants->KICK_HV_SETTLE_MS;
    int32_t time_since_kick_fire_ms = time_since(now_ms, mode_sm->kick_fire_time_ms);
    int kick_drained = time_since_kick_fire_ms >= (int32_t)kick_drain_time_ms;

    // a state's event this pass wins; the kick's waits a pass, kick_fired_pending keeps it
    if (mode_sm->kick_fired_pending == 1 && kick_drained && mode_sm->event.code == EV_NONE) {
        mode_sm->kick_fired_pending = 0;
        float hv_after_kick = inputs->HV_voltage;
        mode_sm->kick_fire_time_ms = 0;

        // voltages are sent in tenths of a volt
        mode_sm->event = (Event){ .code = EV_KICK_FIRED, .a = (int32_t)mode_sm->kick_PW,
                                  .b = (int32_t)(mode_sm->hv_before_kick * 10.0f),
                                  .c = (int32_t)(hv_after_kick * 10.0f) };
    }
    /* END ========================== */
}
/* END ========================== */
