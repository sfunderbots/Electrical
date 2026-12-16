/* NEW ========================== */
// OUTPUT LOGIC of the charge machine: what each state outputs, and nothing else.
// Which state comes next is in charge_next_state_logic.c.
//
// Functions:
//   1. charge_output_logic: switch (state), every output of each state
#include "charge_sm.h"

// switch (state): every output, held for as long as the machine is in the state
void charge_output_logic(ChargeSM *charge_sm, const ChargeInputs *inputs)
{
    // voltages are sent in tenths of a volt
    int32_t HV_tenths = (int32_t)(inputs->HV_voltage * 10.0f);

    // default case: no event (clears last pass's); only the one-pass end states set one
    charge_sm->event = (Event){ .code = EV_NONE };

    switch (charge_sm->state) {
        case WAIT_FOR_BAT:
            // no battery: dump (the hardware's own safe state)
            charge_sm->charge_req = false;
            charge_sm->discharge_req = true;
            charge_sm->charger_disabled = 0;
            break;

        case NEW_CHARGE_FROM_BAT:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case INHIBITED:
            // stop charging and dump
            charge_sm->charge_req = false;
            charge_sm->discharge_req = true;
            charge_sm->charger_disabled = 0;
            break;

        case NOT_CHARGING:
            // stop charging, keep the charge
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case NEW_CHARGE:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case CHARGE_TOGGLE_RESET:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case CHARGE_TOGGLE_WAIT:
            // the rising edge starts a cycle
            charge_sm->charge_req = true;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case CHARGE_STARTED:
            // CHARGE stays high, the LT3750 stops by itself at its target
            charge_sm->charge_req = true;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case CHARGED_TO_50V:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case ASSUMING_CHARGED:
            charge_sm->charge_req = true;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case CHARGE_TOGGLE:
            // low for one pass, so the next high is a new rising edge
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            break;

        case FAULT_UVLO_THERMAL:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;

            // one pass, so it goes once; the supervisor keeps a in STATUS byte 3
            charge_sm->event = (Event){ .code = EV_FAULT, .a = F_CHG_UVLO_THERMAL, .b = HV_tenths, .c = 0 };
            break;

        case FAULT_TOO_SLOW:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            charge_sm->event = (Event){ .code = EV_FAULT, .a = F_CHG_TOO_SLOW, .b = HV_tenths, .c = 0 };
            break;

        case FAULT_OVERVOLTAGE:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            /* CHANGED: F_OVERVOLT renamed F_CHG_OVERVOLT */
            charge_sm->event = (Event){ .code = EV_FAULT, .a = F_CHG_OVERVOLT, .b = HV_tenths, .c = 0 };
            /* END ========================== */
            break;

        /* NEW: Charge not granted fault */
        case FAULT_NOT_GRANTED:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;
            charge_sm->event = (Event){ .code = EV_FAULT, .a = F_CHG_NOT_GRANTED, .b = HV_tenths, .c = 0 };
            break;
        /* END ========================== */

        case SAFE_CHARGE_TEST_DONE:
            charge_sm->charge_req = false;
            charge_sm->discharge_req = false;
            charge_sm->charger_disabled = 0;

            // the end of a bench test, not a fault
            /* CHANGED: HV moved from a to b, where every event keeps it */
            charge_sm->event = (Event){ .code = EV_SAFE_CHG_DONE, .a = 0, .b = HV_tenths, .c = 0 };
            /* END ========================== */
            break;

        case DISABLED:
            // faulty board, dump the caps until a power cycle
            charge_sm->charge_req = false;
            charge_sm->discharge_req = true;
            charge_sm->charger_disabled = 1;
            break;

        default:
            // every state has a case above, so never used
            break;
    }
}
/* END ========================== */
