// Power stage, one function per chart:
//   1. power_stage_crash_check: Crash Check, first in every pass
//   2. power_stage_run_actions: Kick/Chip Action, for kicker_action then chipper_action
//   3. power_stage_apply: Pins, after the charge machine
#include "power_stage.h"
#include "../state_machines/sm_base.h"

// no fault so far
#define NO_FAULT 0

void power_stage_init(PowerStage *power, const Constants *constants, uint32_t now_ms)
{
    power->constants = constants;

    // the reset pull-downs' state: CHARGE low, discharge on
    hal_write_charge(0);
    hal_write_not_discharge(0);

    // outputs
    power->charge_on = false;
    power->dischg_on = true;
    power->event = (Event){ .code = EV_NONE };

    // variables
    power->chg_last_off_ms = now_ms;
    power->dischg_last_off_ms = now_ms;
    power->chg_last_on_ms = now_ms;
    power->crash_pending = false;
    power->crash_code = NO_FAULT;
    power->kicker_checks = (DriverChecks){ 0 };
    power->chipper_checks = (DriverChecks){ 0 };
    power->chipper_action = (KickerAction){ .type = ACT_NONE };
    power->HV_voltage = 0.0f;
}

// ==================================================================== faults and force safe
// event = EV_FAULT, (crash_pending = 1): the Crash Check crashes next pass, after CAN Send
static void fault(PowerStage *power, uint8_t fault_code, int32_t value_c)
{
    int32_t HV_tenths = (int32_t)(power->HV_voltage * 10.0f);
    power->event = (Event){ .code = EV_FAULT, .a = fault_code, .b = HV_tenths, .c = value_c };
    power->crash_pending = true;
    power->crash_code = fault_code;
}

// CHARGE = 0 before ~DISCHARGE = 0 (discharge on); no dead time, something is already wrong
static void charge_and_discharge_safe(PowerStage *power)
{
    hal_write_charge(0);
    hal_write_not_discharge(0);
    power->charge_on = false;
    power->dischg_on = true;
}

// Force safe on the Action chart: its own cause first, so the drivers shut down first
static void force_safe_action(PowerStage *power)
{
    hal_driver_shutdown(KICKER_DRIVER);
    hal_driver_shutdown(CHIPPER_DRIVER);
    charge_and_discharge_safe(power);
}

// Force safe on the Pins chart: CHARGE first, then the drivers
static void force_safe_pins(PowerStage *power)
{
    charge_and_discharge_safe(power);
    hal_driver_shutdown(KICKER_DRIVER);
    hal_driver_shutdown(CHIPPER_DRIVER);
}

// ==================================================================== Crash Check
uint8_t power_stage_crash_check(PowerStage *power, float HV_voltage)
{
    power->event = (Event){ .code = EV_NONE };
    power->HV_voltage = HV_voltage;

    // last pass's fault has been sent, so crash now
    uint8_t crash_code = NO_FAULT;
    if (power->crash_pending) {
        crash_code = power->crash_code;
    }

    return crash_code;
}

// ==================================================================== Kick/Chip Action
// action? on the chart. Returns a fault code, or NO_FAULT if the action went to the driver
static uint8_t hand_on_action(PowerStage *power, const KickerAction *action, DriverId driver, DriverChecks *checks)
{
    uint8_t fault_code = NO_FAULT;

    switch (action->type) {
        case ACT_FIRE_PW:
        case ACT_START_PWM:
            if (action->type == ACT_START_PWM) {
                checks->pwm_started = true;
            }

            if (power->charge_on) {
                // Kick / Damp Charge Hold drop CHARGE first, so the mode machine is broken: not fired
                fault_code = F_FIRE_WHILE_CHARGING;
            } else {
                // reset before the PIO starts: the pulse begins microseconds later, resetting after would wipe it
                hal_pin_edges_reset(driver);
                hal_driver_run(driver, action);
                checks->fire_time_ms = hal_now_ms();
                checks->pulse_pending = true;

                // a new fire ends the stop check, its pulses would look like a failed stop
                checks->stop_pending = false;
            }
            break;

        case ACT_STOP_PWM:
            // every stop goes to the driver, a safety net if a hold is somehow running
            hal_driver_run(driver, action);

            // Idle / Charge Mode / Not Ready stop every pass: only reset the latches once
            if (checks->pwm_started) {
                checks->stop_time_ms = hal_now_ms();
                checks->stop_pending = true;
                checks->pwm_started = false;

                // a stop ends the fire check, it resets the latches the fire check waits on
                checks->pulse_pending = false;

                // after the abort: the hold's last pulses before the stop must not count
                hal_pin_edges_reset(driver);
            }
            break;

        default:
            // none, renew PWM, set duty: no rule, passed straight on
            hal_driver_run(driver, action);
            break;
    }

    return fault_code;
}

// The Kick/Chip Action chart for one driver
static void run_action(PowerStage *power, const KickerAction *action, DriverId driver, DriverChecks *checks)
{
    int32_t pulse_check_ms = (int32_t)power->constants->PULSE_CHECK_MS;

    // the first fault ends the chart
    uint8_t fault_code = NO_FAULT;

    if (power->crash_pending) {
        // a fault already happened this pass: touch nothing else
        force_safe_action(power);
    } else if (!hal_driver_selftest_ok(driver)) {
        // can only fail on the first pass, before CHARGE can go high
        fault_code = F_DRIVER_SELFTEST;
    } else {
        // ---- 10 ms after a fire or start PWM: the pin must have risen and fallen
        if (checks->pulse_pending && time_since(hal_now_ms(), checks->fire_time_ms) > pulse_check_ms) {
            checks->pulse_pending = false;
            if (!hal_pin_rise_seen(driver)) {
                fault_code = F_NO_PULSE_AFTER_FIRE;
            } else if (!hal_pin_fall_seen(driver)) {
                fault_code = F_STUCK_HIGH_AFTER_FIRE;
            }
        }

        // ---- 10 ms after a stop PWM: no pulse, and the pin low
        if (fault_code == NO_FAULT && checks->stop_pending
            && time_since(hal_now_ms(), checks->stop_time_ms) > pulse_check_ms) {
            checks->stop_pending = false;
            if (hal_pin_rise_seen(driver)) {
                fault_code = F_PULSE_AFTER_STOP;
            } else if (hal_pin_high(driver)) {
                fault_code = F_STUCK_HIGH_AFTER_STOP;
            }
        }

        // ---- nothing running, so the pin must be low
        if (fault_code == NO_FAULT && hal_driver_idle(driver) && hal_pin_high(driver)) {
            fault_code = F_STUCK_HIGH_AT_REST;
        }

        // ---- the action itself
        if (fault_code == NO_FAULT) {
            fault_code = hand_on_action(power, action, driver, checks);
        }
    }

    if (fault_code != NO_FAULT) {
        fault(power, fault_code, (int32_t)driver);
        force_safe_action(power);
    }
}

void power_stage_run_actions(PowerStage *power, const KickerAction *kicker_action)
{
    run_action(power, kicker_action, KICKER_DRIVER, &power->kicker_checks);
    run_action(power, &power->chipper_action, CHIPPER_DRIVER, &power->chipper_checks);
}

// ==================================================================== Pins
// chg_allowed: nothing on, 50 ms since the discharge turned off, both drivers idle
static bool chg_allowed(const PowerStage *power)
{
    int32_t time_since_dischg_off = time_since(hal_now_ms(), power->dischg_last_off_ms);

    // strict >: a 1 ms clock could pass >= 50 after 49.x ms
    return !power->charge_on && !power->dischg_on
           && time_since_dischg_off > (int32_t)power->constants->CHG_DISCHARGE_DEADTIME_MS
           && hal_driver_idle(KICKER_DRIVER) && hal_driver_idle(CHIPPER_DRIVER);
}

// dischg_allowed: nothing on, 50 ms since CHARGE turned off
static bool dischg_allowed(const PowerStage *power)
{
    int32_t time_since_chg_off = time_since(hal_now_ms(), power->chg_last_off_ms);
    return !power->dischg_on && !power->charge_on
           && time_since_chg_off > (int32_t)power->constants->CHG_DISCHARGE_DEADTIME_MS;
}

// Which pin reads back other than written, -1 if both are right
static int32_t wrong_pin(const PowerStage *power)
{
    bool charge_wrong = hal_read_charge() != (power->charge_on ? 1 : 0);
    bool not_discharge_wrong = hal_read_not_discharge() != (power->dischg_on ? 0 : 1);

    int32_t which_pin = -1;
    if (charge_wrong && not_discharge_wrong) {
        which_pin = BOTH_PINS_WRONG;
    } else if (charge_wrong) {
        which_pin = CHARGE_PIN_WRONG;
    } else if (not_discharge_wrong) {
        which_pin = NOT_DISCHARGE_PIN_WRONG;
    }

    return which_pin;
}

void power_stage_apply(PowerStage *power, bool charge_req, bool discharge_req)
{
    if (power->crash_pending) {
        // a fault already happened this pass: touch nothing else
        force_safe_pins(power);
    } else if (charge_req && discharge_req) {
        // carrying on would let CHARGE go high while the discharge is asked for
        fault(power, F_CHARGE_AND_DISCHARGE, 0);
        force_safe_pins(power);
    } else {
        // ---- CHARGE
        if (charge_req) {
            // false is a wait: charge_req stays 1, so the next pass asks again
            if (chg_allowed(power)) {
                hal_write_charge(1);
                power->chg_last_on_ms = hal_now_ms();
                power->charge_on = true;
            }
        } else if (power->charge_on) {
            hal_write_charge(0);
            power->chg_last_off_ms = hal_now_ms();
            power->charge_on = false;
        }

        // ---- DISCHARGE (~DISCHARGE low = discharge on)
        if (discharge_req) {
            if (dischg_allowed(power)) {
                hal_write_not_discharge(0);
                power->dischg_on = true;
            }
        } else if (power->dischg_on) {
            hal_write_not_discharge(1);
            power->dischg_last_off_ms = hal_now_ms();
            power->dischg_on = false;
        }

        // ---- the pins read back as written
        int32_t which_pin = wrong_pin(power);
        if (which_pin >= 0) {
            fault(power, F_CHG_PIN_READBACK, which_pin);
            force_safe_pins(power);
        }
    }
}

int32_t power_stage_time_since_last_chg(const PowerStage *power, uint32_t now_ms)
{
    return time_since(now_ms, power->chg_last_on_ms);
}
