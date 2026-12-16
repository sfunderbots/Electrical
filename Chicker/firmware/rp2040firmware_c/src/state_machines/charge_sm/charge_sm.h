/* NEW ========================== */
// Charge machine, chart page 5 (flowcharts/charge-sm.drawio).
// The same machine as rp2040firmware/state_machines/charge_sm/, state for state.
#ifndef CHARGE_SM_H
#define CHARGE_SM_H

#include <stdbool.h>
#include <stdint.h>
#include "../../constants.h"
#include "../../comms/protocol.h"

// ---------------------------------------------------------------------------------------- states
typedef enum {
    WAIT_FOR_BAT = 0,           // "Wait for Bat" (start)
    NEW_CHARGE_FROM_BAT,        // "New Charge from Bat" (wait 2 s after the battery appears)
    INHIBITED,                  // "Inhibited": stop charging and dump the caps
    NOT_CHARGING,               // "Not Charging": stop charging, keep the caps charged
    NEW_CHARGE,                 // "New Charge" (CHARGE low 50 ms)
    CHARGE_TOGGLE_RESET,        // "Charge Toggle Reset" (waits at the 500 ms GUARD)
    CHARGE_TOGGLE_WAIT,         // "Charge Toggle Wait": CHARGE high, did the charger start?
    CHARGE_STARTED,             // "Charge Started": charging, wait for the 4500 ms check
    CHARGED_TO_50V,             // "Charged to ~50V" (safe_chg bench test only)
    ASSUMING_CHARGED,           // "Assuming Charged": cycle verified, wait for the 5 s top-off
    CHARGE_TOGGLE,              // "Charge Toggle": CHARGE low for one pass, then a new cycle
    DISABLED,                   // "Disabled" (one-way)
    FAULT_OVERVOLTAGE,          // "overvoltage fault" (one pass)
    FAULT_UVLO_THERMAL,         // "UVLO/thermal fault" (one pass)
    FAULT_TOO_SLOW,             // "Too slow to charge fault" (one pass)
    SAFE_CHARGE_TEST_DONE,      // "Safe Charge Test Done": bench test finished, not a fault (one pass)
    /* NEW: the power stage never granted CHARGE */
    FAULT_NOT_GRANTED,          // "Charge not granted fault" (one pass)
    /* END ========================== */

    CHARGE_STATE_COUNT
} ChargeState;

// Everything the charge machine reads, filled by the main loop every pass
typedef struct {
    // battery monitor: 1 = 14.4-17.0 V, debounced
    uint8_t battery_ok;

    // mode machine: 1 = stop charging AND dump the caps; 1 = stop charging, keep the caps
    uint8_t chg_stop_mode_ctrl;
    uint8_t chg_hold_mode_ctrl;

    // LT3750 DONE pin: 1 = charging
    uint8_t done_state;

    // "done == 1, latched": DONE went high since CHARGE last went high
    uint8_t done_latched;

    /* CHANGED: was charge_pin, the chart's name */
    // 1 = the power stage has granted CHARGE high
    uint8_t charge_on;
    /* END ========================== */

    // only for the overvoltage ANY STATE box
    float HV_voltage;
} ChargeInputs;

typedef struct {
    const Constants *constants;
    ChargeState state;
    uint32_t state_start_time_ms;

    // ---- outputs: requests, the power stage drives the pins
    bool charge_req;
    bool discharge_req;

    // to the supervisor: 1 = Disabled, ready drops
    uint8_t charger_disabled;

    // EV_FAULT / EV_SAFE_CHG_DONE for CAN Send
    Event event;

    // ---- what the arrows depend on
    // "time since last chg" counts from here; boot counts, the 2 s battery wait outlasts the 500 ms GUARD
    uint32_t last_chg_time_ms;

    /* CHANGED: was prev_charge_pin */
    // charge_on on the previous pass
    uint8_t prev_charge_on;
    /* END ========================== */

    // readings in a row at or above OVERVOLT_V
    uint32_t overvolt_readings;
} ChargeSM;

void charge_sm_init(ChargeSM *charge_sm, const Constants *constants, uint32_t now_ms);

// once per main loop pass: next state, then outputs. Takes one arrow at most
void charge_sm_update_state(ChargeSM *charge_sm, uint32_t now_ms, const ChargeInputs *inputs);

// the current state as text, for telemetry
const char *charge_sm_state_name(const ChargeSM *charge_sm);

// ---- the two logic files (charge_next_state_logic.c, charge_output_logic.c)
int charge_next_state_logic(const ChargeSM *charge_sm, uint32_t now_ms, const ChargeInputs *inputs);
void charge_output_logic(ChargeSM *charge_sm, const ChargeInputs *inputs);

#endif
/* END ========================== */
