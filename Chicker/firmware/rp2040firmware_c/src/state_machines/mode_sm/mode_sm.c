// Mode machine: setup, update_state, Renew Command, Assign Kick, STATUS byte 0.
// Next state logic is in mode_next_state_logic.c, output logic in mode_output_logic.c.
//
// Functions:
//   1. mode_sm_init: Not Ready's values, the C stand-in for __init__
//   2. mode_sm_update_state: once per main loop pass, Renew Command, next state, outputs
//   3. mode_sm_assign_kick: the Assign Kick flowchart, run by the beam interrupt
//   4. mode_sm_status_mode: STATUS byte 0, which sheet the machine is on
//   5. mode_sm_state_name: the state's name, for telemetry
//   6. renew_command: latches a DAMP or AUTOKICK in every state
#include <stddef.h>
#include "mode_sm.h"
#include "../sm_base.h"

static const char *const MODE_STATE_NAMES[MODE_STATE_COUNT] = {
    "NotReady", "IdleMode", "ChargeMode",
    "DeArmKick", "KickReady", "WaitForSpacing", "ArmKick", "WaitForKick", "KickChargeHold", "KickWithPWAssigned",
    "Timeout",
    "DeArmDamp", "DampReady", "WaitForSpacingAndHV", "DampChargeHold", "InitialKick", "WaitForSettle",
    "StartDampingPWM", "Wait", "RenewDamp", "HVDutyAdjustment", "StopPWM", "CoilOffWait",
    "DampDone", "ArmExpired",
};

void mode_sm_init(ModeSM *mode_sm, const Constants *constants, uint32_t now_ms)
{
    mode_sm->constants = constants;
    mode_sm->state = NOT_READY;
    mode_sm->state_start_time_ms = now_ms;

    // Outputs, Not Ready's values
    mode_sm->chg_stop_mode_ctrl = 1;
    mode_sm->chg_hold_mode_ctrl = 0;
    mode_sm->armed = 0;
    mode_sm->kicker_action = (KickerAction){ .type = ACT_NONE };
    mode_sm->event = (Event){ .code = EV_NONE };

    // The chart's variables
    mode_sm->mode = MODE_NONE;
    mode_sm->new_kick_request = 0;
    mode_sm->kick_PW = constants->KICK_MIN_US;
    mode_sm->kick_timer_start_ms = now_ms;
    mode_sm->kick_assigned = 0;
    mode_sm->damp_active = 0;
    // the kick's and the damp's HV before
    mode_sm->kick_fired_pending = 0;
    mode_sm->hv_before_kick = 0.0f;
    mode_sm->kick_fire_time_ms = 0;
    mode_sm->hv_before_damp = 0.0f;
    mode_sm->new_damp_request = 0;
    mode_sm->damp_freq = constants->DAMP_FREQ_DEFAULT;
    mode_sm->damp_duty_percent = constants->DAMP_DUTY_DEFAULT;
    mode_sm->damp_timeout_ms = constants->DAMP_HOLD_MS_DEFAULT;
    mode_sm->damp_initial_kick_PW = constants->DAMP_INITIAL_KICK_US;
    mode_sm->damp_timer_start_ms = now_ms;
    mode_sm->hv_adjust_timer_start_ms = now_ms;
    mode_sm->pwm_start_HV_voltage = 0.0f;
    mode_sm->pwm_start_time_ms = now_ms;
    mode_sm->adjusted_duty = 0.0f;
}

// ==================================================================== Renew Command flowchart
// A DAMP or AUTOKICK is latched in every state; Which Mode? decides if it also switches
static void renew_command(ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    const Constants *constants = mode_sm->constants;
    const Command *command = inputs->command;

    if (command == NULL) {
        // no command this pass
    } else if (command->mode == MODE_DAMP) {
        // Damp Ready starts the damp, Wait takes it as the renew
        mode_sm->new_damp_request = 1;

        // the latest command wins: a DAMP after an AUTOKICK in the damp cancels the kick
        mode_sm->new_kick_request = 0;

        // capped, not rejected, so the damp still runs
        mode_sm->damp_freq = capped_u32(command->freq_hz, constants->DAMP_FREQ_MIN, constants->DAMP_FREQ_MAX);
        mode_sm->damp_duty_percent = capped_float(command->duty, constants->DAMP_DUTY_MIN, constants->DAMP_DUTY_MAX);
        mode_sm->damp_timeout_ms = capped_u32(command->hold_ms, 0, constants->DAMP_HOLD_MS_MAX);
        mode_sm->damp_initial_kick_PW = capped_u32(command->init_kick_us, constants->KICK_MIN_US,
                                                   constants->DAMP_INITIAL_KICK_MAX_US);
        mode_sm->damp_timer_start_ms = now_ms;
    } else if (command->mode == MODE_AUTOKICK) {
        // Kick Ready starts the kick, the damp's Wait stops the PWM for it
        mode_sm->new_kick_request = 1;

        // the GUARD's cap: out of range still fires, at the nearest limit
        mode_sm->kick_PW = capped_u32(command->width_us, constants->KICK_MIN_US, constants->KICK_MAX_US);

        // the 2 s timeout and the damp's 100 ms beam blank both count from here
        mode_sm->kick_timer_start_ms = now_ms;
    } else {
        // IDLE or CHARGE: nothing to latch, Which Mode? switches
    }
}

// ==================================================================== called by the main loop
void mode_sm_update_state(ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs)
{
    // 1. Renew Command, before the state's arrows
    renew_command(mode_sm, now_ms, inputs);

    // 2. Next state logic
    int next_state = mode_next_state_logic(mode_sm, now_ms, inputs);

    // 3. Change state, the only place it changes
    if (next_state != NO_STATE_CHANGE) {
        mode_sm->state = (ModeState)next_state;
        mode_sm->state_start_time_ms = now_ms;
    }

    // 4. Output logic, every pass: outputs hold for the whole state
    mode_output_logic(mode_sm, now_ms, inputs);
}

void mode_sm_assign_kick(ModeSM *mode_sm, bool beam_on)
{
    // latched until a De-arm state
    if (beam_on && mode_sm->armed == 1) {
        mode_sm->kick_assigned = 1;
    }
}

uint8_t mode_sm_status_mode(const ModeSM *mode_sm)
{
    uint8_t status_mode = STATUS_DAMP;

    // the Mode sheet's states are numbered as STATUS numbers them
    if (mode_sm->state <= CHARGE_MODE) {
        status_mode = (uint8_t)mode_sm->state;
    } else if (mode_sm->state <= TIMEOUT) {
        status_mode = STATUS_AUTOKICK;
    }

    return status_mode;
}

const char *mode_sm_state_name(const ModeSM *mode_sm)
{
    return MODE_STATE_NAMES[mode_sm->state];
}
