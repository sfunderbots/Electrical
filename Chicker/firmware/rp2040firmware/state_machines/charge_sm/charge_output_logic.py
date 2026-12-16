# /* CHANGED: was set once on entry (fault reason, cycles, Disabled's event), plus a PINS table in charge_sm.py */
# OUTPUT LOGIC of the charge machine: what each state outputs, and nothing else.
# Which state comes next is in charge_next_state_logic.py.

from comms import protocol as P
from state_machines.charge_sm.charge_sm import (
    WAIT_FOR_BAT, NEW_CHARGE_FROM_BAT, INHIBITED, NOT_CHARGING, NEW_CHARGE, CHARGE_TOGGLE_RESET, CHARGE_TOGGLE_WAIT,
    CHARGE_STARTED, CHARGED_TO_50V, ASSUMING_CHARGED, CHARGE_TOGGLE, DISABLED, FAULT_OVERVOLTAGE, FAULT_UVLO_THERMAL,
    FAULT_TOO_SLOW, SAFE_CHARGE_TEST_DONE, FAULT_NOT_GRANTED)


class ChargeOutputLogic:
    """
    Output logic of the charge machine.

    Functions:
      1. _output_logic: switch (state), every output of each state
    """
    def _output_logic(self, inputs):
        """switch (state): every output, held for as long as the machine is in the state."""
        # voltages are sent in tenths of a volt
        HV_tenths = int(inputs.HV_voltage * 10)

        # default case: no event (clears last pass's); only the one-pass end states set one
        self.event = None

        if self.state == WAIT_FOR_BAT:
            # no battery: dump (the hardware's own safe state)
            self.charge_req = False
            self.discharge_req = True
            self.charger_disabled = 0

        elif self.state == NEW_CHARGE_FROM_BAT:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == INHIBITED:
            # stop charging and dump
            self.charge_req = False
            self.discharge_req = True
            self.charger_disabled = 0

        elif self.state == NOT_CHARGING:
            # stop charging, keep the charge
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == NEW_CHARGE:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == CHARGE_TOGGLE_RESET:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == CHARGE_TOGGLE_WAIT:
            # the rising edge starts a cycle
            self.charge_req = True
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == CHARGE_STARTED:
            # CHARGE stays high, the LT3750 stops by itself at its target
            self.charge_req = True
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == CHARGED_TO_50V:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == ASSUMING_CHARGED:
            self.charge_req = True
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == CHARGE_TOGGLE:
            # low for one pass, so the next high is a new rising edge
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

        elif self.state == FAULT_UVLO_THERMAL:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

            # one pass, so it goes once; the supervisor keeps a in STATUS byte 3
            self.event = (P.EV_FAULT, P.F_CHG_UVLO_THERMAL, HV_tenths, 0)

        elif self.state == FAULT_TOO_SLOW:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0
            self.event = (P.EV_FAULT, P.F_CHG_TOO_SLOW, HV_tenths, 0)

        elif self.state == FAULT_OVERVOLTAGE:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0
            # /* CHANGED: F_OVERVOLT renamed F_CHG_OVERVOLT */
            self.event = (P.EV_FAULT, P.F_CHG_OVERVOLT, HV_tenths, 0)
            # /* END ========================== */

        # /* NEW: Charge not granted fault */
        elif self.state == FAULT_NOT_GRANTED:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0
            self.event = (P.EV_FAULT, P.F_CHG_NOT_GRANTED, HV_tenths, 0)
        # /* END ========================== */

        elif self.state == SAFE_CHARGE_TEST_DONE:
            self.charge_req = False
            self.discharge_req = False
            self.charger_disabled = 0

            # the end of a bench test, not a fault
            # /* CHANGED: HV moved from a to b, where every event keeps it */
            self.event = (P.EV_SAFE_CHG_DONE, 0, HV_tenths, 0)
            # /* END ========================== */

        elif self.state == DISABLED:
            # faulty board, dump the caps until a power cycle
            self.charge_req = False
            self.discharge_req = True
            self.charger_disabled = 1
# /* END ========================== */
