/* NEW ========================== */
// Mode machine (flowcharts/mode-sm.drawio, kick-sheet.drawio, damp-sheet.drawio; docs/plans/MODE-MERGE-PLAN.md).
// The same machine as rp2040firmware/state_machines/mode_sm/, state for state.
#ifndef MODE_SM_H
#define MODE_SM_H

#include <stdbool.h>
#include <stdint.h>
#include "../../constants.h"
#include "../../comms/protocol.h"
#include "../../hardware/kicker_action.h"

// ---------------------------------------------------------------------------------------- states
// Numbered by sheet, so status_mode and the sheet functions can test a range
typedef enum {
    // ---- Mode sheet
    NOT_READY = 0,              // "Not Ready" (start): the supervisor's ready == 0
    IDLE_MODE,                  // "Idle Mode": no charging, caps dumped
    CHARGE_MODE,                // "Charge Mode": charging, nothing armed

    // ---- Kick sheet
    DE_ARM_KICK,                // "De-arm Kick": the kick sheet starts and ends here (one pass)
    KICK_READY,                 // "Kick Ready": waits for an AUTOKICK
    WAIT_FOR_SPACING,           // "Wait for Spacing": 500 ms since the last pulse
    ARM_KICK,                   // "Arm Kick": the beam may assign from now (one pass)
    WAIT_FOR_KICK,              // "Wait for Kick": the ball, or the 2 s timeout
    KICK_CHARGE_HOLD,           // "Kick Charge Hold": waits for done == 0
    KICK_WITH_PW_ASSIGNED,      // "Kick with PW Assigned": fires (one pass)
    TIMEOUT,                    // "Timeout": no ball in 2 s (one pass)

    // ---- Damp sheet
    DE_ARM_DAMP,                // "De-arm Damp": the damp sheet starts here (one pass)
    DAMP_READY,                 // "Damp Ready": waits for a DAMP
    WAIT_FOR_SPACING_AND_HV,    // "Wait for Spacing and HV": 500 ms since the last pulse, HV >= 180 V
    DAMP_CHARGE_HOLD,           // "Damp Charge Hold": waits for done == 0
    INITIAL_KICK,               // "Initial Kick": throws the plunger out to meet the ball (one pass)
    WAIT_FOR_SETTLE,            // "Wait for Settle": 5 x PW after the Initial Kick ends
    START_DAMPING_PWM,          // "Start Damping PWM" (one pass)
    WAIT,                       // "Wait": the PWM holds the ball
    RENEW_DAMP,                 // "Renew Damp": a repeat DAMP, renew the PWM (one pass)
    HV_DUTY_ADJUSTMENT,         // "HV Duty Adjustment": duty corrected for HV, every 25 ms (one pass)
    STOP_PWM,                   // "Stop PWM": an AUTOKICK during the damp lets the ball go (one pass)
    COIL_OFF_WAIT,              // "Coil Off Wait": 50 ms for the solenoid current, then Wait for Kick
    DAMP_DONE,                  // "Damp Done": timeout or HV <= 30 V (one pass)
    ARM_EXPIRED,                // "Arm Expired": an AUTOKICK inside the 100 ms blank, the damp ended (one pass)

    MODE_STATE_COUNT
} ModeState;

// "mode" in Not Ready: no mode yet, so any command is a different one
#define MODE_NONE 0xFF

// STATUS byte 0 for the Kick and Damp sheets (the Mode sheet's states are their own numbers)
#define STATUS_AUTOKICK 3
#define STATUS_DAMP 4

// Everything the mode machine reads, filled by the main loop every pass
typedef struct {
    // supervisor: 1 = board safe, commands accepted, charging allowed
    uint8_t ready;

    // supervisor: one Pi command per pass, NULL otherwise
    const Command *command;

    // cap voltage (V)
    float HV_voltage;

    // LT3750 DONE pin: 0 = the charger is not running
    uint8_t done_state;

    // kicker driver: any pulse, kick or damp (the PWM's last pulse is when it stopped)
    uint32_t time_since_last_pulse_ms;

    // the same in us, for Wait for Settle
    uint32_t time_since_last_pulse_us;
} ModeInputs;

typedef struct {
    const Constants *constants;
    ModeState state;
    uint32_t state_start_time_ms;

    // ---- outputs
    // to Charge: 1 = stop charging and dump; 1 = stop charging, keep the caps
    uint8_t chg_stop_mode_ctrl;
    uint8_t chg_hold_mode_ctrl;

    // to FL_ARMED and Assign Kick; volatile because the beam interrupt reads it
    volatile uint8_t armed;

    // to the kicker driver, and an event for CAN Send
    KickerAction kicker_action;
    Event event;

    // ---- the chart's variables, each keeps its value until a state or a flowchart sets it
    // the mode the machine is in (MODE_IDLE / CHARGE / AUTOKICK / DAMP), MODE_NONE in Not Ready
    uint8_t mode;

    // the kick: an AUTOKICK is waiting (latched, command is only there for one pass)
    uint8_t new_kick_request;

    // "PW", capped to 100-5000 us when taken
    uint32_t kick_PW;

    // "kick_timer" counts from here, restarted by every AUTOKICK
    uint32_t kick_timer_start_ms;

    // the beam saw the ball while armed, latched until a De-arm state; volatile, the beam interrupt sets it
    volatile uint8_t kick_assigned;

    // Initial Kick until the damp ends: an AUTOKICK is a real kick, not a switch
    uint8_t damp_active;

    /* NEW: EV_KICK_FIRED waits for the HV after the kick (Kick sheet's EVERY PASS box) */
    // a kick fired and its EV_KICK_FIRED isn't sent yet
    uint8_t kick_fired_pending;

    // HV in the pass the kick was asked for
    float hv_before_kick;

    // "kick_fire_time": the pass the kick was asked for; the driver's pulse time is a pass late
    uint32_t kick_fire_time_ms;
    /* END ========================== */

    // the damp: a DAMP is waiting for Damp Ready or Wait
    uint8_t new_damp_request;

    // "settings", capped when taken
    uint32_t damp_freq;
    float damp_duty_percent;
    uint32_t damp_timeout_ms;
    uint32_t damp_initial_kick_PW;

    // "damp_timer" counts from here, restarted by every DAMP and by Start Damping PWM
    uint32_t damp_timer_start_ms;

    // "hv_adjust_timer" counts from here, restarted by HV Duty Adjustment
    uint32_t hv_adjust_timer_start_ms;

    /* NEW: EV_DAMP_DONE's start HV, from before the Initial Kick */
    // HV in the pass the Initial Kick was asked for
    float hv_before_damp;
    /* END ========================== */

    /* CHANGED: start HV no longer in EV_DAMP_DONE, hv_before_damp is */
    // Code-only, not on the chart: start HV for the duty formula, start time for EV_DAMP_DONE's hold ms
    /* END ========================== */
    float pwm_start_HV_voltage;
    uint32_t pwm_start_time_ms;

    // current damping duty (%), also in the telemetry
    float adjusted_duty;
} ModeSM;

// ---- called by the main loop
void mode_sm_init(ModeSM *mode_sm, const Constants *constants, uint32_t now_ms);

// once per main loop pass: Renew Command, next state, outputs. Takes one arrow at most
void mode_sm_update_state(ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs);

// Assign Kick, run by the beam interrupt
void mode_sm_assign_kick(ModeSM *mode_sm, bool beam_on);

// STATUS byte 0: 0 Not Ready, 1 Idle, 2 Charge, 3 Kick sheet, 4 Damp sheet
uint8_t mode_sm_status_mode(const ModeSM *mode_sm);

// the current state as text, for telemetry
const char *mode_sm_state_name(const ModeSM *mode_sm);

// ---- the two logic files (mode_next_state_logic.c, mode_output_logic.c)
int mode_next_state_logic(const ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs);
void mode_output_logic(ModeSM *mode_sm, uint32_t now_ms, const ModeInputs *inputs);

#endif
/* END ========================== */
