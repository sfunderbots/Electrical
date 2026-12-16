/* NEW ========================== */
// Charge machine: setup and update_state.
// Next state logic is in charge_next_state_logic.c, output logic in charge_output_logic.c.
//
// Functions:
//   1. charge_sm_init: Wait for Bat's values, the C stand-in for __init__
//   2. charge_sm_update_state: once per main loop pass, picks the next state and sets the outputs
//   3. charge_sm_state_name: the state's name, for telemetry
#include "charge_sm.h"
#include "../sm_base.h"

static const char *const CHARGE_STATE_NAMES[CHARGE_STATE_COUNT] = {
    "WaitForBat", "NewChargeFromBat", "Inhibited", "NotCharging", "NewCharge", "ChargeToggleReset",
    "ChargeToggleWait", "ChargeStarted", "ChargedTo50V", "AssumingCharged", "ChargeToggle", "Disabled",
    /* CHANGED: FaultNotGranted added */
    "FaultOvervoltage", "FaultUVLOThermal", "FaultTooSlow", "SafeChargeTestDone", "FaultNotGranted",
    /* END ========================== */
};

void charge_sm_init(ChargeSM *charge_sm, const Constants *constants, uint32_t now_ms)
{
    charge_sm->constants = constants;
    charge_sm->state = WAIT_FOR_BAT;
    charge_sm->state_start_time_ms = now_ms;

    // Outputs, Wait for Bat's values
    charge_sm->charge_req = false;
    charge_sm->discharge_req = true;
    charge_sm->charger_disabled = 0;
    charge_sm->event = (Event){ .code = EV_NONE };

    // What the arrows depend on
    charge_sm->last_chg_time_ms = now_ms;
    charge_sm->prev_charge_on = 0;
    charge_sm->overvolt_readings = 0;
}

void charge_sm_update_state(ChargeSM *charge_sm, uint32_t now_ms, const ChargeInputs *inputs)
{
    /* CHANGED: charge_pin renamed charge_on */
    // 1. "time since last chg" starts when the CHARGE pin really goes high.
    //    The power stage can hold it back (dead time, kicker busy).
    if (inputs->charge_on == 1 && charge_sm->prev_charge_on == 0) {
        charge_sm->last_chg_time_ms = now_ms;
    }

    charge_sm->prev_charge_on = inputs->charge_on;
    /* END ========================== */

    // Count readings in a row, one noisy reading is not an overvoltage
    if (inputs->HV_voltage >= charge_sm->constants->OVERVOLT_V) {
        charge_sm->overvolt_readings += 1;
    } else {
        charge_sm->overvolt_readings = 0;
    }

    // 2. Next state logic
    int next_state = charge_next_state_logic(charge_sm, now_ms, inputs);

    // 3. Change state, the only place it changes
    if (next_state != NO_STATE_CHANGE) {
        charge_sm->state = (ChargeState)next_state;
        charge_sm->state_start_time_ms = now_ms;
    }

    // 4. Output logic, every pass: outputs hold for the whole state
    charge_output_logic(charge_sm, inputs);
}

const char *charge_sm_state_name(const ChargeSM *charge_sm)
{
    return CHARGE_STATE_NAMES[charge_sm->state];
}
/* END ========================== */
