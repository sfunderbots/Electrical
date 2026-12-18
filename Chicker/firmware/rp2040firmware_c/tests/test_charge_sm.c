// The charge machine on the PC: a full cycle, the top-off, the hold, and the faults.
#include <string.h>
#include "test_harness.h"
#include "../src/state_machines/charge_sm/charge_sm.h"
#include "../src/state_machines/sm_base.h"

// one loop pass on the board, about 2 ms
#define PASS_MS 2

// ---- the fake board around the machine
static ChargeSM charge_sm;
static ChargeInputs inputs;
static uint32_t now_ms;

// 0 = the power stage holds CHARGE back, for the not-granted fault
static bool power_stage_grants;

// the power stage's last CHARGE rising edge; boot counts
static uint32_t chg_last_on_ms;

// a fresh machine, no battery, the mode machine asking for a dump
static void start(void)
{
    now_ms = 1000;
    charge_sm_init(&charge_sm, &default_constants, now_ms);
    memset(&inputs, 0, sizeof inputs);
    inputs.chg_stop_mode_ctrl = 1;
    power_stage_grants = true;
    chg_last_on_ms = now_ms;
}

// one pass; the power stage follows charge_req at once (its dead time is its own test)
static void step(void)
{
    now_ms += PASS_MS;
    inputs.time_since_last_chg = time_since(now_ms, chg_last_on_ms);
    charge_sm_update_state(&charge_sm, now_ms, &inputs);

    // the power stage's timer restarts only when CHARGE really goes high
    uint8_t charge_on = (charge_sm.charge_req && power_stage_grants) ? 1 : 0;
    if (charge_on == 1 && inputs.charge_on == 0) {
        chg_last_on_ms = now_ms;
    }
    inputs.charge_on = charge_on;
}

static void run_for(uint32_t time_ms)
{
    uint32_t end_ms = now_ms + time_ms;
    while ((int32_t)(end_ms - now_ms) > 0) {
        step();
    }
}

static int in_state(ChargeState state)
{
    return charge_sm.state == state;
}

// passes until the machine is in state, for one-pass states; gives up after limit_ms
static void step_until(ChargeState state, uint32_t limit_ms)
{
    uint32_t end_ms = now_ms + limit_ms;
    while (!in_state(state) && (int32_t)(end_ms - now_ms) > 0) {
        step();
    }
}

// battery in, Charge Mode, stop the moment Charge Toggle Wait starts
static void to_charge_toggle_wait(void)
{
    start();
    inputs.battery_ok = 1;
    inputs.chg_stop_mode_ctrl = 0;
    step_until(CHARGE_TOGGLE_WAIT, default_constants.BATT_SETTLE_MS + 100);
}

void test_charge_sm(void)
{
    printf("\n== charge cycle\n");
    start();
    step();
    CHECK("no battery: Wait for Bat, dumping", in_state(WAIT_FOR_BAT) && charge_sm.discharge_req);
    inputs.battery_ok = 1;
    step();
    CHECK("battery but stop: stays", in_state(WAIT_FOR_BAT));
    inputs.chg_stop_mode_ctrl = 0;
    step();
    CHECK("battery and Charge -> New Charge from Bat", in_state(NEW_CHARGE_FROM_BAT));
    run_for(default_constants.BATT_SETTLE_MS - 10);
    CHECK("waits 2 s", in_state(NEW_CHARGE_FROM_BAT));
    run_for(20);
    step();
    CHECK("-> Charge Toggle Wait, CHARGE high", in_state(CHARGE_TOGGLE_WAIT) && charge_sm.charge_req);

    inputs.done_latched = 1;
    inputs.done_state = 1;
    run_for(default_constants.CHARGE_START_CHECK_MS + 4);
    CHECK("DONE edge -> Charge Started", in_state(CHARGE_STARTED));
    inputs.done_state = 0;
    run_for(default_constants.CHARGE_TIMEOUT_MS);
    CHECK("DONE low by 4500 ms -> Assuming Charged", in_state(ASSUMING_CHARGED));
    step_until(CHARGE_TOGGLE, default_constants.TOPOFF_PERIOD_MS - default_constants.CHARGE_TIMEOUT_MS + 10);
    CHECK("5 s -> Charge Toggle (top-off)", in_state(CHARGE_TOGGLE));
    step();
    CHECK("one pass low, then a new cycle", in_state(CHARGE_TOGGLE_WAIT));

    printf("\n== hold and stop\n");
    to_charge_toggle_wait();
    inputs.chg_hold_mode_ctrl = 1;
    step();
    CHECK("hold -> Not Charging, caps kept", in_state(NOT_CHARGING) && !charge_sm.discharge_req);
    inputs.chg_hold_mode_ctrl = 0;
    step();
    CHECK("hold released -> New Charge", in_state(NEW_CHARGE));
    inputs.chg_stop_mode_ctrl = 1;
    step();
    CHECK("stop -> Inhibited, dumping", in_state(INHIBITED) && charge_sm.discharge_req);
    inputs.battery_ok = 0;
    step();
    CHECK("battery gone -> Wait for Bat", in_state(WAIT_FOR_BAT));

    printf("\n== faults\n");
    to_charge_toggle_wait();
    inputs.done_latched = 0;
    step_until(FAULT_UVLO_THERMAL, default_constants.CHARGE_START_CHECK_MS + 10);
    CHECK("no DONE edge -> UVLO/thermal fault", in_state(FAULT_UVLO_THERMAL));
    CHECK("EV_FAULT UVLO", charge_sm.event.code == EV_FAULT && charge_sm.event.a == F_CHG_UVLO_THERMAL);
    inputs.battery_ok = 0;
    step();
    CHECK("a fault ends in Disabled even without battery", in_state(DISABLED) && charge_sm.charger_disabled == 1);

    to_charge_toggle_wait();
    inputs.done_latched = 1;
    inputs.done_state = 1;
    run_for(default_constants.CHARGE_TIMEOUT_MS + 10);
    CHECK("DONE still high at 4500 ms -> too slow", in_state(FAULT_TOO_SLOW) || in_state(DISABLED));

    to_charge_toggle_wait();
    inputs.HV_voltage = 230.0f;
    step();
    step();
    CHECK("two readings over 225 V: not yet", !in_state(FAULT_OVERVOLTAGE));
    step();
    CHECK("three readings -> overvoltage fault", in_state(FAULT_OVERVOLTAGE));
    CHECK("EV_FAULT b = HV in tenths", charge_sm.event.code == EV_FAULT && charge_sm.event.b == 2300);
    CHECK("EV_FAULT overvoltage", charge_sm.event.a == F_CHG_OVERVOLT);

    // a short hold-back just waits, no false UVLO/thermal fault
    to_charge_toggle_wait();
    power_stage_grants = false;
    inputs.charge_on = 0;
    inputs.done_latched = 0;
    run_for(default_constants.CHARGE_START_CHECK_MS + 100);
    CHECK("CHARGE held back: waits in Charge Toggle Wait", in_state(CHARGE_TOGGLE_WAIT) && charge_sm.charge_req);
    power_stage_grants = true;
    inputs.done_latched = 1;
    run_for(default_constants.CHARGE_START_CHECK_MS + 10);
    CHECK("granted later -> Charge Started", in_state(CHARGE_STARTED));

    // never granted: the not-granted fault at 1 s
    to_charge_toggle_wait();
    power_stage_grants = false;
    inputs.charge_on = 0;
    run_for(default_constants.CHARGE_GRANT_TIMEOUT_MS - 10);
    CHECK("not granted, under 1 s: still waiting", in_state(CHARGE_TOGGLE_WAIT));
    step_until(FAULT_NOT_GRANTED, 20);
    CHECK("not granted for 1 s -> not granted fault", in_state(FAULT_NOT_GRANTED));
    CHECK("EV_FAULT not granted", charge_sm.event.code == EV_FAULT && charge_sm.event.a == F_CHG_NOT_GRANTED);
    step();
    CHECK("not granted fault -> Disabled", in_state(DISABLED) && charge_sm.charger_disabled == 1);
}
