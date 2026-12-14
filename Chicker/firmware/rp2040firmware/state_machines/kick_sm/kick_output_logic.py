# /* NEW ========================== */
# OUTPUT LOGIC of the kick machine: what each state outputs, and nothing else.
# Which state comes next is in kick_next_state_logic.py.

from comms import protocol as P
from hardware.kicker import NO_KICKER_ACTION, ACT_FIRE_PW, ACT_ABORT
from state_machines.kick_sm.kick_sm import (
    DE_ARM_KICK, READY, WAIT_FOR_SPACING, ARM_KICK, WAIT_FOR_KICK, CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, TIMEOUT,
    ABORT_KICK)


class KickOutputLogic:
    """
    Output logic of the kick machine.

    Functions:
      1. _output_logic: switch (state), every output, then the state's variables
    """
    def _output_logic(self, inputs):
        """switch (state): every output, then the state's variables. armed is always written first."""
        if self.state == DE_ARM_KICK:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

            # every ending passes here; new_request is kept so Ready starts it
            self.kick_assigned = 0

        elif self.state == READY:
            self.armed = 0
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == WAIT_FOR_SPACING:
            self.armed = 0
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == ARM_KICK:
            # the beam may assign from now
            self.armed = 1
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == WAIT_FOR_KICK:
            self.armed = 1
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == CHARGE_HOLD:
            self.armed = 1

            # CHARGE must be low before a pulse
            self.kick_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # armed through the fire, De-arm Kick drops it
            self.armed = 1
            self.kick_wants_chg_hold = 1
            self.kicker_action = (ACT_FIRE_PW, self.kick_PW)

            # voltages are sent in tenths of a volt
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_KICK_FIRED, self.kick_PW, HV_tenths, 0)

            # one AUTOKICK = one kick, an AUTOKICK this pass was only a renew
            self.new_request = 0

        elif self.state == TIMEOUT:
            self.armed = 0
            self.kick_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION

            # b = 1: it was armed, no ball came
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, 1, 0)

            # a late ball must not be kicked
            self.new_request = 0

        elif self.state == ABORT_KICK:
            self.armed = 0
            self.kick_wants_chg_hold = 0

            # pin low now, cuts a pulse in flight
            self.kicker_action = (ACT_ABORT,)
            self.event = None

            # never fire a request latched before the disable
            self.new_request = 0
# /* END ========================== */
